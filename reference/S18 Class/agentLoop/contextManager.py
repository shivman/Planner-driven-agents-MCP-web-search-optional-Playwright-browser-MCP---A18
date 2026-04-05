# contextManager.py - Essential Functionality + Simple Output Chain

import networkx as nx
import json
import time
from datetime import datetime
from pathlib import Path
import asyncio
from action.executor import run_user_code
from agentLoop.session_serializer import SessionSerializer
from agentLoop.graph_validator import GraphValidator
from agentLoop.citation_sanitize import sanitize_step_output
from utils.utils import log_step, log_error
import pdb


def _normalize_plan_edge(edge) -> tuple[str, str] | None:
    """
    Planner JSON often omits or renames edge keys. Accept common aliases so we don't KeyError on 'source'.
    """
    if isinstance(edge, (list, tuple)) and len(edge) == 2:
        return str(edge[0]), str(edge[1])
    if not isinstance(edge, dict):
        return None
    data = edge.get("data")
    if isinstance(data, dict):
        edge = {**edge, **data}
    src = edge.get("source") or edge.get("from") or edge.get("src") or edge.get("start") or edge.get("u")
    tgt = edge.get("target") or edge.get("to") or edge.get("dst") or edge.get("end") or edge.get("v")
    if src is not None and tgt is not None:
        return str(src), str(tgt)
    return None


class ExecutionContextManager:
    def __init__(self, plan_graph: dict, session_id: str = None, original_query: str = None, file_manifest: list = None, debug_mode: bool = False):
        # Build NetworkX graph
        self.plan_graph = nx.DiGraph()
        
        # Store metadata
        self.plan_graph.graph['session_id'] = session_id or str(int(time.time()))[-8:]
        self.plan_graph.graph['original_query'] = original_query
        self.plan_graph.graph['file_manifest'] = file_manifest or []
        self.plan_graph.graph['created_at'] = datetime.utcnow().isoformat()
        self.plan_graph.graph['status'] = 'running'
        self.plan_graph.graph['output_chain'] = {}  # SIMPLE: Store raw outputs
        
        # Add ROOT node
        self.plan_graph.add_node("ROOT", description="Initial Query", agent="System", status='completed')

        # Build plan DAG
        for node in plan_graph.get("nodes", []):
            if not isinstance(node, dict):
                log_step(f"Skipping non-dict plan node: {node!r}", symbol="⚠️")
                continue
            nid = node.get("id") or node.get("step_id") or node.get("node_id")
            if not nid:
                log_step(f"Skipping plan node without id: {node!r}", symbol="⚠️")
                continue
            self.plan_graph.add_node(
                str(nid),
                **{k: v for k, v in node.items() if k != "id"},
                id=str(nid),
                status="pending",
                output=None,
                error=None,
                cost=0.0,
                start_time=None,
                end_time=None,
                execution_time=0.0,
            )
            
        raw_edges = list(plan_graph.get("edges", []) or [])
        # NetworkX / some LLMs emit "links" instead of "edges"
        if not raw_edges and plan_graph.get("links"):
            raw_edges = list(plan_graph.get("links", []) or [])
        for edge in raw_edges:
            pair = _normalize_plan_edge(edge)
            if pair is None:
                log_step(
                    f"Skipping malformed plan edge (need source/target or from/to): {edge!r}",
                    symbol="⚠️",
                )
                continue
            self.plan_graph.add_edge(pair[0], pair[1])

        # Validate graph
        validator = GraphValidator()
        validation_results = validator.validate_execution_graph(self.plan_graph, verbose=not debug_mode)
        if not validation_results["is_valid"]:
            raise ValueError(f"Invalid execution graph: {'; '.join(validation_results['errors'])}")
        
        self.plan_graph.graph['validation_results'] = validation_results
        self.debug_mode = debug_mode

    def get_ready_steps(self):
        """Return steps ready to run"""
        try:
            topo_order = list(nx.topological_sort(self.plan_graph))
            return [node for node in topo_order 
                    if node != "ROOT" and 
                    self.plan_graph.nodes[node]['status'] == 'pending' and
                    all(self.plan_graph.nodes[pred]['status'] == 'completed' 
                       for pred in self.plan_graph.predecessors(node))]
        except nx.NetworkXError:
            return []

    @staticmethod
    def _resolve_read_key(read_key: str, output_chain: dict) -> str | None:
        """Planner sometimes emits T001_output; output_chain keys are step ids (T001)."""
        if read_key in output_chain:
            return read_key
        for suffix in ("_output", "_result", "_out"):
            if read_key.endswith(suffix) and len(read_key) > len(suffix):
                base = read_key[: -len(suffix)]
                if base in output_chain:
                    return base
        return None

    def get_inputs(self, reads):
        """SIMPLE: Just pass previous outputs - NO COMPLEX EXTRACTION!"""
        inputs = {}
        output_chain = self.plan_graph.graph['output_chain']

        for read_key in reads:
            resolved = self._resolve_read_key(read_key, output_chain)
            if resolved is not None:
                inputs[read_key] = output_chain[resolved]
            else:
                log_step(f"⚠️  Missing dependency: '{read_key}' not found", symbol="❓")

        return inputs

    def mark_running(self, step_id):
        """Mark step as running"""
        self.plan_graph.nodes[step_id]['status'] = 'running'
        self.plan_graph.nodes[step_id]['start_time'] = datetime.utcnow().isoformat()
        self._auto_save()

    def _has_executable_code(self, output):
        """Check if output contains executable code"""
        if not isinstance(output, dict):
            return False
        return ("files" in output or "code_variants" in output or 
                any(k.startswith("CODE_") for k in output.keys()) or
                any(key in output for key in ["tool_calls", "schedule_tool", "browser_commands", "python_code"]))
    
    async def _auto_execute_code(self, step_id, output):
        """Execute code - ESSENTIAL functionality"""
        node_data = self.plan_graph.nodes[step_id]
        reads = node_data.get("reads", [])
        
        # Get input data for execution context
        reads_data = {}
        output_chain = self.plan_graph.graph['output_chain']
        for read_key in reads:
            resolved = self._resolve_read_key(read_key, output_chain)
            if resolved is not None:
                reads_data[read_key] = output_chain[resolved]

        try:
            result = await run_user_code(
                output_data=output,
                multi_mcp=getattr(self, 'multi_mcp', None),
                session_id=self.plan_graph.graph['session_id'],
                inputs=reads_data  # ONLY pass inputs - no globals_schema
            )
            
            # 🚨 PRINT EXECUTOR RESULT HERE
            print(f"\n🚨 EXECUTOR RESULT for {step_id}:")
            print(f"Status: {result.get('status', 'NO_STATUS')}")
            print(f"Result: {result.get('result', 'NO_RESULT')}")
            print(f"Full executor response: {result}")
            print("=" * 80)
            
            node_data["execution_result"] = result
            return result
        except Exception as e:
            error_msg = f"Code execution failed: {str(e)}"
            log_error(error_msg)
            return {"status": "failed", "error": error_msg}

    async def mark_done(self, step_id, output=None, cost=None, input_tokens=None, output_tokens=None):
        """SIMPLE: Store output directly - NO COMPLEX EXTRACTION!"""
        
        node_agent = self.plan_graph.nodes[step_id].get("agent")

        # Execute code if present
        final_output = output
        execution_result = None
        
        if output and self._has_executable_code(output):
            log_step(f"🔧 Executing code for {step_id}", symbol="⚙️")
            execution_result = await self._auto_execute_code(step_id, output)
            
            # Merge execution results properly
            if isinstance(output, dict) and execution_result.get("status") == "success":
                final_output = output.copy()
                final_output["execution_result"] = execution_result
                
                # FIXED: Extract actual data from execution result
                if execution_result.get("result"):
                    # If result is a dict, merge it
                    if isinstance(execution_result["result"], dict):
                        final_output.update(execution_result["result"])
                    else:
                        # If result is not a dict, store it as 'data'
                        final_output["data"] = execution_result["result"]
                
                # Also include any tool outputs or files
                if execution_result.get("created_files"):
                    final_output["created_files"] = execution_result["created_files"]

        final_output = sanitize_step_output(node_agent, final_output)
        
        # SIMPLE: Store the output directly in chain
        self.plan_graph.graph['output_chain'][step_id] = final_output
        
        # Update node status
        node_data = self.plan_graph.nodes[step_id]
        node_data.update({
            'status': 'completed',
            'output': final_output,
            'cost': cost or 0.0,
            'input_tokens': input_tokens or 0,
            'output_tokens': output_tokens or 0,
            'end_time': datetime.utcnow().isoformat(),
            'execution_result': execution_result  # ← FIXED: Store execution result in node
        })
        
        if node_data['start_time']:
            start = datetime.fromisoformat(node_data['start_time'])
            end = datetime.fromisoformat(node_data['end_time'])
            node_data['execution_time'] = (end - start).total_seconds()
        
        # 🔍 DEBUG: Check for empty output and trigger breakpoint
        if isinstance(final_output, dict):
            is_empty = (
                not final_output or 
                final_output == {} or
                all(not v for k, v in final_output.items() if k not in ["call_self", "reasoning", "execution_result"])
            )
            
            if is_empty:
                print(f"\n🚨 DEBUG: {step_id} has EMPTY output after execution!")
                print(f"   Original output: {output}")
                print(f"   Execution result: {execution_result}")
                print(f"   Final output: {final_output}")
                print(f"   Node data: {node_data}")
                print(f"   Output chain: {self.plan_graph.graph['output_chain'].get(step_id, 'NOT_FOUND')}")
                print(f"   Starting PDB debugger...")

        log_step(f"✅ {step_id} completed - output stored in chain", symbol="📦")
        self._auto_save()

    def mark_failed(self, step_id, error=None):
        """Mark step as failed"""
        node_data = self.plan_graph.nodes[step_id]
        node_data.update({
            'status': 'failed',
            'end_time': datetime.utcnow().isoformat(),
            'error': str(error) if error else None
        })
        
        if node_data['start_time']:
            start = datetime.fromisoformat(node_data['start_time'])
            end = datetime.fromisoformat(node_data['end_time'])
            node_data['execution_time'] = (end - start).total_seconds()
            
        log_error(f"❌ {step_id} failed: {error}")
        self._auto_save()

    def get_step_data(self, step_id):
        """Get step data"""
        return self.plan_graph.nodes[step_id]

    def all_done(self):
        """Check if execution is complete"""
        return all(self.plan_graph.nodes[node_id]['status'] in ['completed', 'failed']
                  for node_id in self.plan_graph.nodes if node_id != "ROOT")

    def get_execution_summary(self):
        """Get execution summary"""
        completed = sum(1 for node_id in self.plan_graph.nodes 
                       if node_id != "ROOT" and 
                       self.plan_graph.nodes[node_id].get('status') == 'completed')
        failed = sum(1 for node_id in self.plan_graph.nodes 
                    if node_id != "ROOT" and 
                    self.plan_graph.nodes[node_id].get('status') == 'failed')
        total = len(self.plan_graph.nodes) - 1
        
        # Calculate costs and tokens
        total_cost = sum(self.plan_graph.nodes[node_id].get('cost', 0.0) 
                        for node_id in self.plan_graph.nodes if node_id != "ROOT")
        
        total_input_tokens = sum(self.plan_graph.nodes[node_id].get('input_tokens', 0) 
                               for node_id in self.plan_graph.nodes if node_id != "ROOT")
        
        total_output_tokens = sum(self.plan_graph.nodes[node_id].get('output_tokens', 0) 
                                for node_id in self.plan_graph.nodes if node_id != "ROOT")
        
        return {
            "session_id": self.plan_graph.graph['session_id'],
            "original_query": self.plan_graph.graph['original_query'],
            "completed_steps": completed,
            "failed_steps": failed,
            "total_steps": total,
            "total_cost": total_cost,
            "total_input_tokens": total_input_tokens,
            "total_output_tokens": total_output_tokens,
            "output_chain": self.plan_graph.graph['output_chain']
        }

    def set_multi_mcp(self, multi_mcp):
        """Set multi_mcp reference"""
        self.multi_mcp = multi_mcp

    def _auto_save(self):
        """Auto-save session"""
        if not self.debug_mode:
            try:
                SessionSerializer.save_session(self.plan_graph, session_type="regular")
            except Exception as e:
                log_error(f"Auto-save failed: {e}")

    def get_session_data(self):
        """Get session data for analysis - ESSENTIAL for output_analyzer"""
        return {
            "session_id": self.plan_graph.graph['session_id'],
            "output_chain": self.plan_graph.graph['output_chain'],
            "nodes": dict(self.plan_graph.nodes(data=True)),
            "links": list(self.plan_graph.edges()),
            "original_query": self.plan_graph.graph.get('original_query', ''),
            "created_at": self.plan_graph.graph.get('created_at', ''),
            "execution_summary": self.get_execution_summary()
        }

    @classmethod
    def load_session(cls, session_file: Path, debug_mode: bool = False):
        """Load session from disk"""
        plan_graph = SessionSerializer.load_session(session_file)
        context = cls.__new__(cls)
        context.plan_graph = plan_graph
        context.debug_mode = debug_mode
        return context
