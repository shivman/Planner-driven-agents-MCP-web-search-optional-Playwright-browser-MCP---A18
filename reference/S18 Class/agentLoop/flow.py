# flow.py – SIMPLIFIED Output Chain System

import json
import re
import networkx as nx
import asyncio
from agentLoop.contextManager import ExecutionContextManager
from agentLoop.agents import AgentRunner
from utils.utils import log_step, log_error
from utils.json_parser import parse_llm_json, JsonParsingError
from agentLoop.visualizer import ExecutionVisualizer
from rich.console import Console
from pathlib import Path
from action.executor import run_user_code


def _infer_format_profile(query: str) -> str:
    """Heuristic when planner omits format_profile."""
    q = (query or "").lower()
    if re.search(r"\bjson\b", q) and (
        "only" in q
        or "valid json" in q
        or "no other" in q
        or "return json" in q
        or "as json" in q
        or "in json format" in q
    ):
        return "json_only"
    if any(
        x in q
        for x in (
            "executive summary",
            "clear headings",
            "headings",
            "structure your answer",
            "seraphine",
            "html report",
            "consulting-grade",
            "12 section",
            "12+ section",
        )
    ):
        return "seraphine_html"
    return "plain"


def _infer_session_intent(query: str, format_profile: str) -> str:
    """Heuristic when planner omits intent."""
    fp = format_profile or "plain"
    if fp == "json_only":
        return "structured_json"
    if fp == "seraphine_html":
        return "research_report"
    q = (query or "").lower()
    if re.search(r"\bjson\b", q) and ("only" in q or "valid json" in q or "no other" in q):
        return "structured_json"
    return "direct_answer"


def _query_is_pure_computation(q: str) -> bool:
    """Avoid pointless web search for closed-form / code tasks."""
    ql = (q or "").lower()
    return any(
        p in ql
        for p in (
            "factorial",
            "square root",
            "sqrt(",
            "calculate the",
            "python expression",
            "numeric result",
        )
    )


def _query_needs_web(q: str) -> bool:
    if _query_is_pure_computation(q):
        return False
    ql = (q or "").lower()
    if re.search(r"\bsearch\s+(the\s+)?web\b", ql):
        return True
    if "open the first result" in ql or "open first result" in ql:
        return True
    if "search for" in ql and ("result" in ql or "first" in ql):
        return True
    if "source url" in ql or "sources url" in ql:
        return True
    if "http://" in ql or "https://" in ql:
        return True
    if "example.com" in ql.replace(" ", ""):
        return True
    return False


def _strip_instructional_search_wrapper(raw: str) -> str:
    """
    Turn 'Search the web for X, then summarize...' into a DDG-friendly core string.
    Otherwise the engine matches 'web search help' and similar noise.
    """
    s = (raw or "").strip()
    if not s:
        return s
    low = s.lower().lstrip("*• \t")
    for prefix in (
        "search the web for ",
        "search the web for: ",
        "search the web:",
    ):
        if low.startswith(prefix):
            s = s[len(prefix) :].strip()
            low = s.lower()
            break
    parts = re.split(
        r"\b(?:then|, then)\s+(?:summarize|explain|describe|list|give|provide|open)\b",
        s,
        maxsplit=1,
        flags=re.IGNORECASE,
    )
    s = parts[0].strip().rstrip(",.;:")
    # Prefer a quoted phrase (ASCII or curly quotes)
    mq = re.search(r"[\u201c\"']([^\"\u201d']{8,240})[\u201d\"']", s)
    if mq:
        inner = mq.group(1).strip()
        if inner:
            return inner
    return s


def _retriever_search_query_hint(user_query: str) -> str:
    """
    RetrieverAgent often builds a bad DDG query (e.g. 'search the web' → SEO operator pages).
    Force a high-signal string for common topics.
    """
    q = _strip_instructional_search_wrapper(user_query or "")
    if not q:
        return "web research"
    ql = q.lower()
    if "model context protocol" in ql or (
        re.search(r"\bmcp\b", ql) and ("protocol" in ql or "specification" in ql or "spec" in ql)
    ):
        return (
            "Model Context Protocol MCP specification "
            "modelcontextprotocol.io specification anthropic"
        )
    if re.search(r"\brag\b", ql) and (
        "llm" in ql
        or "language model" in ql
        or "generative" in ql
        or "embedding" in ql
        or "vector" in ql
        or "retrieval augmented" in ql
    ):
        # Avoid leading with bare "retrieval" — search engines match MySQL "Public Key Retrieval", etc.
        # Quote the full phrase and lead with RAG / LLM tokens.
        return (
            'RAG "retrieval augmented generation" LLM large language model '
            "generative AI vector database knowledge grounding explained"
        )
    # Drop trailing rubric ("Use clear headings…") so search matches the topic, not formatting rules.
    q2 = re.sub(
        r"\.\s+(?:Use|Include|Add|Provide|Write|Put)\s+.{1,400}$",
        "",
        q,
        flags=re.IGNORECASE | re.DOTALL,
    ).strip()
    if len(q2) >= 12:
        q = q2
    return q[:800]


def _inject_retriever_web_search_code(output: dict, original_query: str) -> None:
    """
    Overwrite CODE_1 with a deterministic tool call so the model cannot substitute
    an unrelated query (e.g. 'advanced search operators').
    Mutates `output` in place.
    """
    code = output.get("code")
    if not isinstance(code, dict):
        return
    hint = _retriever_search_query_hint(original_query or "")
    if not hint:
        return
    literal = json.dumps(hint)
    injected = (
        f"results = search_web_with_text_content({literal}, 10)\n"
        "output = {'data': results}"
    )
    merged = dict(code)
    merged["CODE_1"] = injected
    output["code"] = merged
    log_step(f"Retriever search query pinned: {hint[:100]}{'…' if len(hint) > 100 else ''}", symbol="🔎")


def _web_answer_needs_strict_citations(q: str) -> bool:
    """e.g. 'three bullet points with one source URL each'."""
    ql = (q or "").lower()
    if "bullet" not in ql:
        return False
    return any(x in ql for x in ("url", "source", "cite", "citation", "link", "http"))


def _query_wants_concise_math_answer(q: str) -> bool:
    """Short numeric tasks (sqrt, factorial): avoid long JSON narrative."""
    if not _query_is_pure_computation(q):
        return False
    ql = (q or "").lower()
    if "python" in ql and any(
        x in ql for x in ("expression", "code", "show the", "copy-past", "copy past")
    ):
        return False
    if any(x in ql for x in ("one sentence", "one line", "one number", "just the number")):
        return True
    if len((q or "").strip()) < 400:
        return True
    return False


def _should_simplify_bloated_explain_plan(query: str, plan_graph: dict) -> bool:
    """Replace multi-retriever mega-DAGs for simple educational explain queries."""
    ql = (query or "").lower()
    if any(
        x in ql
        for x in (
            "deep research",
            "comprehensive report",
            "12 section",
            "12+ section",
            "consulting-grade",
        )
    ):
        return False
    if "search the web" in ql and "bullet" in ql:
        return False
    nodes = plan_graph.get("nodes") or []
    if len(nodes) < 5:
        return False
    ret = sum(
        1 for n in nodes if isinstance(n, dict) and n.get("agent") == "RetrieverAgent"
    )
    if ret < 2:
        return False
    if any(
        x in ql
        for x in (
            "simple terms",
            "non-technical",
            "non technical",
            "for a non-technical",
            "for beginners",
        )
    ):
        return True
    if ("heading" in ql or "headings" in ql) and (
        "executive summary" in ql or "structure your answer" in ql
    ):
        return True
    return False


def _build_simplified_explain_web_plan(query: str) -> dict:
    q = (query or "").strip()
    nodes = [
        {
            "id": "T001",
            "description": "Retrieve a small set of sources for the topic.",
            "agent": "RetrieverAgent",
            "agent_prompt": f"Search the web and collect sources and snippets for: {q}",
            "reads": [],
            "writes": ["T001"],
        },
        {
            "id": "T002",
            "description": "Executive summary and headed markdown from sources.",
            "agent": "ThinkerAgent",
            "agent_prompt": (
                f"Use the retrieval data in inputs to ground factual claims about the web. "
                f"For a non-technical reader: start with a short **Executive summary** (2–4 sentences), "
                f"then use markdown ## headings for each main section. Be concrete. "
                f"Do not begin with 'Let me think', 'I'll walk through', or similar filler. "
                f"Question: {q}"
            ),
            "reads": ["T001"],
            "writes": ["T002"],
        },
    ]
    edges = [
        {"source": "ROOT", "target": "T001"},
        {"source": "T001", "target": "T002"},
    ]
    return {"nodes": nodes, "edges": edges}


def _build_file_fallback_planner_output(query: str) -> dict:
    """When uploads exist but planner failed — Distiller reads files, Thinker answers."""
    q = (query or "").strip()
    nodes = [
        {
            "id": "T001",
            "description": "Extract and summarize uploaded documents for the question.",
            "agent": "DistillerAgent",
            "agent_prompt": (
                f"Summarize the uploaded file(s) and extract points relevant to: {q}"
            ),
            "reads": [],
            "writes": ["T001"],
        },
        {
            "id": "T002",
            "description": "Answer the user using the document summary in inputs.",
            "agent": "ThinkerAgent",
            "agent_prompt": (
                f"The JSON under inputs (document extraction / uploaded files) is your ONLY primary source for "
                f"document facts. Quote or paraphrase it concretely. "
                f"In final_report.detailed, give structured key takeaways (bullet-style paragraphs or numbered "
                f"points): main definitions, architecture/steps, tools, risks, and any checklists from the PDF. "
                f"Start the detailed answer directly (no preamble like 'Let me think through this' or "
                f"'I'll walk you through'). "
                f"Do not answer with a single generic sentence about 'comprehensive guide' unless the prior step "
                f"truly contained no specifics. Do not discuss 'data schema' unless the document is actually "
                f"about schemas. Question: {q}"
            ),
            "reads": ["T001"],
            "writes": ["T002"],
        },
    ]
    edges = [
        {"source": "ROOT", "target": "T001"},
        {"source": "T001", "target": "T002"},
    ]
    return {
        "intent": "direct_answer",
        "format_profile": "plain",
        "plan_graph": {"nodes": nodes, "edges": edges},
        "next_step_id": "T001",
    }


def _build_fallback_planner_output(query: str) -> dict:
    """Minimal valid plan_graph when the LLM planner returns no parseable JSON."""
    fp = _infer_format_profile(query)
    intent = _infer_session_intent(query, fp)
    q = (query or "").strip()

    if fp == "json_only":
        nodes = [
            {
                "id": "T001",
                "description": "Derive the factual answer from the user question.",
                "agent": "ThinkerAgent",
                "agent_prompt": f"Answer accurately and concisely (facts only): {q}",
                "reads": [],
                "writes": ["T001"],
            },
            {
                "id": "T002",
                "description": "Format output exactly as the user requested (e.g. valid JSON only).",
                "agent": "FormatterAgent",
                "agent_prompt": f"Using prior step outputs in inputs, satisfy this with no extra prose: {q}",
                "reads": ["T001"],
                "writes": ["T002"],
            },
        ]
        edges = [
            {"source": "ROOT", "target": "T001"},
            {"source": "T001", "target": "T002"},
        ]
        next_step_id = "T001"
    elif fp == "seraphine_html" or intent == "research_report":
        # Planner JSON failed: Seraphine Formatter often misfires on tiny chains; deliver structured markdown.
        nodes = [
            {
                "id": "T001",
                "description": "Answer with executive summary and section headings (markdown).",
                "agent": "ThinkerAgent",
                "agent_prompt": (
                    f"Write for a non-technical reader. Start with a short **Executive summary** section, "
                    f"then use markdown headings (##) for each main section. Be concrete. "
                    f"Do not begin with 'Let me think' or similar filler. {q}"
                ),
                "reads": [],
                "writes": ["T001"],
            },
        ]
        edges = [{"source": "ROOT", "target": "T001"}]
        next_step_id = "T001"
        intent = "direct_answer"
        fp = "plain"
    elif _query_needs_web(q):
        strict_bullets = _web_answer_needs_strict_citations(q)
        thinker_extra = ""
        if strict_bullets:
            thinker_extra = (
                " Produce EXACTLY three bullet points. Each bullet must include one full https:// URL "
                "from each result's top-level `url` field (the article/page URL). Do not use nested "
                "`images` URLs or image-CDN links as sources. If two or more different page URLs appear "
                "in retrieval, use different URLs across bullets (do not cite the same page three times). "
                "If only one URL was retrieved, you may repeat it only then. "
            )
        nodes = [
            {
                "id": "T001",
                "description": "Retrieve relevant web sources.",
                "agent": "RetrieverAgent",
                "agent_prompt": f"Search the web and collect sources and snippets for: {q}",
                "reads": [],
                "writes": ["T001"],
            },
            {
                "id": "T002",
                "description": "Synthesize answer from retrieved sources; include URLs if requested.",
                "agent": "ThinkerAgent",
                "agent_prompt": (
                    f"Use the retrieval data in inputs. If the question is about RAG in LLMs, "
                    f"RAG means Retrieval-Augmented Generation (not red/amber/green). "
                    f"{thinker_extra}"
                    f"Answer: {q}"
                ),
                "reads": ["T001"],
                "writes": ["T002"],
            },
        ]
        edges = [
            {"source": "ROOT", "target": "T001"},
            {"source": "T001", "target": "T002"},
        ]
        next_step_id = "T001"
        if strict_bullets:
            nodes.append(
                {
                    "id": "T003",
                    "description": "Enforce bullet count and per-bullet URLs.",
                    "agent": "FormatterAgent",
                    "agent_prompt": (
                        f"Using inputs from prior steps, rewrite so the answer strictly satisfies: {q}. "
                        "Use three markdown bullets (`- `). Each line must contain the full https:// URL as "
                        "visible text (not [1](https://...) or [2](https://...) footnotes). "
                        "Prefer a different URL per bullet when T001 lists multiple distinct `url` values; "
                        "at minimum, do not put the same URL on all three bullets if two or more URLs exist. "
                        "Output only the final bullets (no preamble)."
                    ),
                    "reads": ["T001", "T002"],
                    "writes": ["T003"],
                }
            )
            edges.append({"source": "T002", "target": "T003"})
    else:
        if _query_wants_concise_math_answer(q):
            nodes = [
                {
                    "id": "T001",
                    "description": "Give numeric answer in two lines.",
                    "agent": "ThinkerAgent",
                    "agent_prompt": (
                        f"Answer with exactly two lines: "
                        f"Line 1 = only the numeric result (digits and optional decimal point, no words). "
                        f"Line 2 = one short plain sentence explaining it. "
                        f"No Python code, no preamble ('Let me think', 'Certainly', step-by-step narration). "
                        f"Question: {q}"
                    ),
                    "reads": [],
                    "writes": ["T001"],
                }
            ]
            edges = [{"source": "ROOT", "target": "T001"}]
            next_step_id = "T001"
        else:
            comp_extra = ""
            if _query_is_pure_computation(q):
                comp_extra = (
                    " Include the exact numeric result. If the user asked for a Python expression, "
                    "show a copy-pastable line (e.g. math.factorial(10) or import math; math.factorial(10)) "
                    "and the evaluated value in the summary."
                )
            nodes = [
                {
                    "id": "T001",
                    "description": "Answer the user question directly.",
                    "agent": "ThinkerAgent",
                    "agent_prompt": f"{q}{comp_extra}",
                    "reads": [],
                    "writes": ["T001"],
                }
            ]
            edges = [{"source": "ROOT", "target": "T001"}]
            next_step_id = "T001"

    return {
        "intent": intent,
        "format_profile": fp,
        "plan_graph": {"nodes": nodes, "edges": edges},
        "next_step_id": next_step_id,
    }


class AgentLoop4:
    def __init__(self, multi_mcp, strategy="conservative"):
        self.multi_mcp = multi_mcp
        self.strategy = strategy
        self.agent_runner = AgentRunner(multi_mcp)

    async def run(self, query, file_manifest, uploaded_files):
        # Phase 1: File Profiling (if files exist)
        file_profiles = {}
        if uploaded_files:
            file_list_text = "\n".join([f"- File {i+1}: {Path(f).name} (full path: {f})" 
                                       for i, f in enumerate(uploaded_files)])
            
            grounded_instruction = f"""Profile and summarize each file's structure, columns, content type.

IMPORTANT: Use these EXACT file names in your response:
{file_list_text}

Profile each file separately and return details."""

            file_result = await self.agent_runner.run_agent(
                "DistillerAgent",
                {
                    "task": "profile_files",
                    "files": uploaded_files,
                    "instruction": grounded_instruction,
                    "writes": ["file_profiles"]
                }
            )
            if file_result["success"]:
                file_profiles = file_result["output"]

        # Phase 2: Planning
        plan_result = await self.agent_runner.run_agent(
            "PlannerAgent",
            {
                "original_query": query,
                "planning_strategy": self.strategy,
                "file_manifest": file_manifest,
                "file_profiles": file_profiles
            }
        )

        if not plan_result["success"]:
            raise RuntimeError(f"Planning failed: {plan_result['error']}")

        # Planner sometimes returns prose + JSON; first parse may leave only {"response": raw}
        if "plan_graph" not in plan_result.get("output", {}):
            raw = plan_result.get("output", {}).get("response")
            if isinstance(raw, str) and raw.strip():
                try:
                    reparsed = parse_llm_json(raw)
                    if isinstance(reparsed, dict):
                        plan_result["output"] = {**plan_result["output"], **reparsed}
                except JsonParsingError:
                    pass

        if "plan_graph" not in plan_result.get("output", {}):
            log_step(
                "Planner JSON unusable — using built-in fallback DAG.",
                symbol="🧯",
            )
            if file_manifest:
                fb = _build_file_fallback_planner_output(query)
            else:
                fb = _build_fallback_planner_output(query)
            plan_result["output"] = {**plan_result.get("output", {}), **fb}
        
        plan_graph = plan_result["output"]["plan_graph"]
        if isinstance(plan_graph, dict) and _should_simplify_bloated_explain_plan(
            query, plan_graph
        ):
            log_step(
                "Simplifying over-built planner graph for concise educational explain.",
                symbol="✂️",
            )
            plan_graph = _build_simplified_explain_web_plan(query)
            plan_result["output"]["plan_graph"] = plan_graph
            plan_result["output"]["intent"] = "direct_answer"
            plan_result["output"]["format_profile"] = "plain"
            plan_result["output"]["next_step_id"] = "T001"

        format_profile = plan_result["output"].get("format_profile")
        if not format_profile:
            format_profile = _infer_format_profile(query)
        session_intent = plan_result["output"].get("intent")
        if not session_intent:
            session_intent = _infer_session_intent(query, format_profile)

        # Phase 3: Simple Output Chain Execution
        context = ExecutionContextManager(
            plan_graph,
            session_id=None,
            original_query=query,
            file_manifest=file_manifest
        )
        context.plan_graph.graph["session_intent"] = session_intent
        context.plan_graph.graph["format_profile"] = format_profile
        context.plan_graph.graph["uploaded_file_paths"] = list(uploaded_files or [])

        context.set_multi_mcp(self.multi_mcp)
        
        # Store initial files in output chain
        if file_profiles:
            context.plan_graph.graph['output_chain']['file_profiles'] = file_profiles

        # Store uploaded files directly
        for file_info in file_manifest:
            context.plan_graph.graph['output_chain'][file_info['name']] = file_info['path']

        # Phase 4: Execute with simple output chaining
        await self._execute_dag(context)
        return context

    async def _execute_dag(self, context):
        """Execute DAG with simple output chaining"""
        visualizer = ExecutionVisualizer(context)
        console = Console()
        
        MAX_CONCURRENT_AGENTS = 4
        max_iterations = 20
        iteration = 0

        while not context.all_done() and iteration < max_iterations:
            iteration += 1
            console.print(visualizer.get_layout())
            
            ready_steps = context.get_ready_steps()
            if not ready_steps:
                if any(context.plan_graph.nodes[n]['status'] == 'failed' 
                       for n in context.plan_graph.nodes):
                    break
                await asyncio.sleep(0.3)
                continue

            # Rate limiting
            batch_size = min(len(ready_steps), MAX_CONCURRENT_AGENTS)
            current_batch = ready_steps[:batch_size]
            
            print(f"🚀 Executing batch: {current_batch}")

            # Mark running
            for step_id in current_batch:
                context.mark_running(step_id)
            
            # Execute batch
            tasks = [self._execute_step(step_id, context) for step_id in current_batch]
            results = await asyncio.gather(*tasks, return_exceptions=True)

            # Process results - SIMPLE!
            for step_id, result in zip(current_batch, results):
                if isinstance(result, Exception):
                    context.mark_failed(step_id, str(result))
                elif result["success"]:
                    await context.mark_done(step_id, result["output"])
                else:
                    context.mark_failed(step_id, result["error"])

            if len(ready_steps) > batch_size:
                await asyncio.sleep(5)

    async def _execute_step(self, step_id, context):
        """SIMPLE: Execute step with direct output passing and code execution"""
        step_data = context.get_step_data(step_id)
        agent_type = step_data["agent"]
        
        # SIMPLE: Get raw outputs from previous steps
        inputs = context.get_inputs(step_data.get("reads", []))
        
        # Build agent input
        def build_agent_input(instruction=None, previous_output=None):
            base = {
                "step_id": step_id,
                "agent_prompt": instruction or step_data.get("agent_prompt", step_data["description"]),
                "reads": step_data.get("reads", []),
                "writes": step_data.get("writes", []),
                "inputs": inputs,  # Direct output passing!
                "original_query": context.plan_graph.graph['original_query'],
                "session_intent": context.plan_graph.graph.get("session_intent", "direct_answer"),
                "format_profile": context.plan_graph.graph.get("format_profile", "plain"),
                "session_context": {
                    "session_id": context.plan_graph.graph['session_id'],
                    "file_manifest": context.plan_graph.graph['file_manifest']
                },
                **({"previous_output": previous_output} if previous_output else {})
            }
            if agent_type == "FormatterAgent":
                fp = context.plan_graph.graph.get("format_profile", "plain")
                if fp in ("seraphine_html", "research_report", "html_report"):
                    base["all_outputs"] = dict(context.plan_graph.graph.get("output_chain", {}))
            if agent_type == "DistillerAgent":
                mf = context.plan_graph.graph.get("file_manifest") or []
                paths = [
                    m["path"]
                    for m in mf
                    if isinstance(m, dict) and m.get("path") and Path(m["path"]).exists()
                ]
                if paths:
                    base["files"] = paths
            if agent_type == "RetrieverAgent":
                base["enforced_search_query"] = _retriever_search_query_hint(
                    context.plan_graph.graph.get("original_query") or ""
                )
            return base

        # Execute first iteration
        agent_input = build_agent_input()
        result = await self.agent_runner.run_agent(agent_type, agent_input)
        
        # NEW: Handle code execution if agent returned code variants
        if result["success"] and "code" in result["output"]:
            log_step(f"🔧 {step_id}: Agent returned code variants, executing...", symbol="⚙️")

            if agent_type == "RetrieverAgent":
                _inject_retriever_web_search_code(
                    result["output"],
                    context.plan_graph.graph.get("original_query") or "",
                )

            # Prepare executor input
            executor_input = {
                "code_variants": result["output"]["code"],  # CODE_1, CODE_2, etc.
            }
            
            # Execute code variants sequentially until one succeeds
            try:
                execution_result = await run_user_code(
                    executor_input, 
                    self.multi_mcp, 
                    context.plan_graph.graph['session_id'] or "default_session",
                    inputs  # Pass inputs to code execution
                )
                
                # Handle execution results
                if execution_result["status"] == "success":
                    log_step(f"✅ {step_id}: Code execution succeeded", symbol="🎉")
                    
                    # Extract the actual result from code execution
                    code_output = execution_result.get("code_results", {}).get("result", {})
                    
                    # Combine agent output with code execution results
                    combined_output = {
                        **result["output"].get("output", {}),  # Agent's direct output
                        **code_output  # Code execution results
                    }
                    
                    # Update result with combined output
                    result["output"] = combined_output
                    
                elif execution_result["status"] == "partial_failure":
                    log_step(f"⚠️ {step_id}: Code execution partial failure", symbol="⚠️")
                    
                    # Try to extract any successful results
                    code_output = execution_result.get("code_results", {}).get("result", {})
                    if code_output:
                        combined_output = {
                            **result["output"].get("output", {}),
                            **code_output
                        }
                        result["output"] = combined_output
                    else:
                        # Mark as failed
                        result["success"] = False
                        result["error"] = f"Code execution failed: {execution_result.get('error', 'Unknown error')}"
                        
                else:
                    log_step(f"❌ {step_id}: Code execution failed", symbol="🚨")
                    result["success"] = False
                    result["error"] = f"Code execution failed: {execution_result.get('error', 'Unknown error')}"
                    
            except Exception as e:
                log_step(f"💥 {step_id}: Code execution exception: {e}", symbol="❌")
                result["success"] = False
                result["error"] = f"Code execution exception: {str(e)}"
        
        # Handle call_self if needed
        if result["success"] and result["output"].get("call_self"):
            log_step(f"🔄 CALL_SELF triggered for {step_id}", symbol="🔄")
            
            # Second iteration with previous output
            second_input = build_agent_input(
                instruction=result["output"].get("next_instruction", "Continue"),
                previous_output=result["output"]
            )
            
            second_result = await self.agent_runner.run_agent(agent_type, second_input)
            
            # Handle code execution for second iteration too
            if second_result["success"] and "code" in second_result["output"]:
                log_step(f"🔧 {step_id}: Second iteration returned code variants", symbol="⚙️")

                if agent_type == "RetrieverAgent":
                    _inject_retriever_web_search_code(
                        second_result["output"],
                        context.plan_graph.graph.get("original_query") or "",
                    )

                executor_input = {
                    "code_variants": second_result["output"]["code"],
                }
                
                try:
                    execution_result = await run_user_code(
                        executor_input,
                        self.multi_mcp,
                        context.plan_graph.graph['session_id'] or "default_session",
                        inputs
                    )
                    
                    if execution_result["status"] == "success":
                        code_output = execution_result.get("code_results", {}).get("result", {})
                        combined_output = {
                            **second_result["output"].get("output", {}),
                            **code_output
                        }
                        second_result["output"] = combined_output
                    else:
                        second_result["success"] = False
                        second_result["error"] = f"Code execution failed: {execution_result.get('error')}"
                        
                except Exception as e:
                    second_result["success"] = False
                    second_result["error"] = f"Code execution exception: {str(e)}"
            
            # Store iteration data
            step_data['iterations'] = [
                {"iteration": 1, "output": result["output"]},
                {"iteration": 2, "output": second_result["output"] if second_result["success"] else None}
            ]
            step_data['call_self_used'] = True
            
            return second_result if second_result["success"] else result
        
        if result["success"] and "clarification_request" in result:
            log_step(f"🤔 {step_id}: Clarification needed", symbol="❓")
            
            # Get user input
            clarification = result["clarification_request"]
            user_response = await self._get_user_input(clarification)
            
            # CREATE the actual node output (ClarificationAgent doesn't do this)
            result["output"] = {
                "user_choice": user_response,
                "clarification_provided": clarification["message"]
            }
            
            # Mark as successful
            result["success"] = True
        
        return result

