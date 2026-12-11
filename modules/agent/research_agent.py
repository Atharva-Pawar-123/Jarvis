"""
modules/agent/research_agent.py — Autonomous Deep Research Agent for JARVIS
=============================================================================
Conducts multi-query web research, synthesizes facts, resolves conflicting
claims, and compiles structured analytical dossiers with formal citations.
"""

import asyncio
import logging
import re
from typing import Dict, Any, List, Optional
from datetime import datetime

logger = logging.getLogger(__name__)


class DeepResearchAgent:
    """Multi-query autonomous researcher that fetches and synthesizes citations."""

    def __init__(self, llm, web_search_engine, browser_agent=None):
        self.llm = llm
        self.search_engine = web_search_engine
        self.browser_agent = browser_agent

    async def conduct_research(
        self,
        topic: str,
        max_subqueries: int = 3,
        step_callback: Optional[Any] = None
    ) -> Dict[str, Any]:
        """
        Conducts multi-angle deep research:
        1. Formulates 2-3 focused subqueries
        2. Queries search engine for each
        3. Extracts snippets and cross-references facts
        4. Synthesizes a structured markdown dossier with citations
        """
        logger.info(f"Deep Research Agent starting inquiry on: {topic}")

        if step_callback:
            try:
                cb_res = step_callback({
                    "type": "agent_event",
                    "event_type": "planning",
                    "description": f"Decomposing research topic into subqueries: '{topic}'"
                })
                if asyncio.iscoroutine(cb_res):
                    await cb_res
            except Exception:
                pass

        # Step 1: Query expansion
        prompt = (
            f"You are a research director. Formulate {max_subqueries} targeted web search queries "
            f"to comprehensively research this subject: '{topic}'.\n"
            "Return ONLY a JSON array of query strings, e.g. [\"query 1\", \"query 2\"]."
        )
        raw_queries = await asyncio.to_thread(self.llm.generate, [{"role": "user", "content": prompt}], False)

        subqueries = [topic]
        try:
            match = re.search(r'\[.*\]', raw_queries, re.DOTALL)
            if match:
                import json
                parsed = json.loads(match.group(0))
                if isinstance(parsed, list) and len(parsed) > 0:
                    subqueries = [str(q) for q in parsed[:max_subqueries]]
        except Exception:
            subqueries = [topic, f"{topic} latest updates", f"{topic} key facts"]

        findings = []
        sources: List[Dict[str, Any]] = []
        retrieved_now = datetime.utcnow().isoformat() + "Z"

        def _extract_structured_sources(query_str: str, raw_result: Any) -> List[Dict[str, Any]]:
            from urllib.parse import urlparse
            extracted: List[Dict[str, Any]] = []
            if isinstance(raw_result, list):
                items = raw_result
            elif isinstance(raw_result, dict) and isinstance(raw_result.get("results"), list):
                items = raw_result["results"]
            else:
                items = None

            if items is not None:
                for idx, item in enumerate(items):
                    if isinstance(item, dict):
                        url = str(item.get("url") or item.get("link") or f"https://search.local/{idx+1}")
                        host = urlparse(url).hostname or "local-search"
                        extracted.append({
                            "title": str(item.get("title") or f"Result for {query_str}"),
                            "url": url,
                            "publisher": str(item.get("publisher") or item.get("source") or host),
                            "published_at": item.get("published_at") or item.get("date") or None,
                            "retrieved_at": retrieved_now,
                            "relevant_excerpt": str(item.get("relevant_excerpt") or item.get("snippet") or item.get("content") or "")[:500],
                            "query": query_str,
                        })
                    else:
                        extracted.append({
                            "title": f"Search Result: {query_str}",
                            "url": f"https://search.local/{len(sources)+idx+1}",
                            "publisher": "local-search",
                            "published_at": None,
                            "retrieved_at": retrieved_now,
                            "relevant_excerpt": str(item)[:500],
                            "query": query_str,
                        })
                return extracted

            text = str(raw_result or "")
            urls = re.findall(r"https?://[^\s\)\]>\"']+", text)
            if urls:
                for url in urls[:5]:
                    host = urlparse(url).hostname or "web"
                    extracted.append({
                        "title": f"Source for {query_str} ({host})",
                        "url": url,
                        "publisher": host,
                        "published_at": None,
                        "retrieved_at": retrieved_now,
                        "relevant_excerpt": text[:500],
                        "query": query_str,
                    })
            else:
                extracted.append({
                    "title": f"Search Synthesis: {query_str}",
                    "url": f"https://search.local/query/{len(sources)+1}",
                    "publisher": "web_search_engine",
                    "published_at": None,
                    "retrieved_at": retrieved_now,
                    "relevant_excerpt": text[:500],
                    "query": query_str,
                })
            return extracted

        # Step 2: Execute targeted searches
        for i, q in enumerate(subqueries):
            if step_callback:
                try:
                    cb_res = step_callback({
                        "type": "agent_event",
                        "event_type": "tool_executing",
                        "tool": "web_search",
                        "description": f"Searching ({i+1}/{len(subqueries)}): '{q}'"
                    })
                    if asyncio.iscoroutine(cb_res):
                        await cb_res
                except Exception:
                    pass

            search_out: Any = ""
            try:
                if hasattr(self.search_engine, "search_and_answer"):
                    search_out = await asyncio.to_thread(self.search_engine.search_and_answer, q)
                elif hasattr(self.search_engine, "quick_search"):
                    search_out = await asyncio.to_thread(self.search_engine.quick_search, q)
                else:
                    search_out = str(self.search_engine(q))
            except Exception as e:
                search_out = f"Search failed for '{q}': {e}"

            structured = _extract_structured_sources(q, search_out)
            sources.extend(structured)
            findings.append({"query": q, "results": search_out, "sources": structured})

        # Step 3: Map evidence to claims & detect contradictory evidence
        claims: List[Dict[str, Any]] = []
        contradictions: List[Dict[str, Any]] = []
        for idx, f_item in enumerate(findings):
            excerpt = " ".join(s.get("relevant_excerpt", "") for s in f_item["sources"]).strip()
            urls = [s["url"] for s in f_item["sources"]]
            claims.append({
                "claim_id": f"claim_{idx+1}",
                "claim": f"Finding for '{f_item['query']}': {excerpt[:220]}",
                "source_urls": urls,
                "supporting_excerpts": [s.get("relevant_excerpt", "") for s in f_item["sources"]],
                "contradicted": False,
            })

        # Heuristic contradiction detection across excerpts (negation/opposing claims or conflicting numbers)
        neg_markers = ("however", "contradicts", "disputes", "false", "refutes", "not ", "no evidence", "declined", "decreased")
        pos_markers = ("confirmed", "increased", "achieved", "breakthrough", "proven", "verified")
        for i in range(len(claims)):
            txt_i = " ".join(claims[i]["supporting_excerpts"]).lower()
            has_neg_i = any(m in txt_i for m in neg_markers)
            has_pos_i = any(m in txt_i for m in pos_markers)
            for j in range(i + 1, len(claims)):
                txt_j = " ".join(claims[j]["supporting_excerpts"]).lower()
                has_neg_j = any(m in txt_j for m in neg_markers)
                has_pos_j = any(m in txt_j for m in pos_markers)
                if (has_pos_i and has_neg_j) or (has_neg_i and has_pos_j):
                    claims[i]["contradicted"] = True
                    claims[j]["contradicted"] = True
                    contradictions.append({
                        "claim_ids": [claims[i]["claim_id"], claims[j]["claim_id"]],
                        "sources": list(dict.fromkeys(claims[i]["source_urls"] + claims[j]["source_urls"])),
                        "summary": f"Conflicting evidence detected between {claims[i]['claim_id']} and {claims[j]['claim_id']}.",
                    })

        # Step 4: Synthesis with formal citations
        if step_callback:
            try:
                cb_res = step_callback({
                    "type": "agent_event",
                    "event_type": "planning",
                    "description": "Synthesizing cross-referenced findings into structured research dossier..."
                })
                if asyncio.iscoroutine(cb_res):
                    await cb_res
            except Exception:
                pass

        compiled_context = "\n\n".join([f"### Query: {f['query']}\n{f['results']}" for f in findings])
        synth_prompt = (
            f"You are JARVIS compiling an executive research dossier on: '{topic}'.\n\n"
            f"RAW RESEARCH FINDINGS:\n{compiled_context}\n\n"
            "REQUIREMENTS:\n"
            "1. Executive Summary\n"
            "2. Key Findings & Core Analysis\n"
            "3. Implications & Strategic Takeaways\n"
            "4. Sources & Verification Index\n"
            "Tone: Paul Bettany JARVIS style (poised, sophisticated, addressing sir)."
        )

        dossier = await asyncio.to_thread(self.llm.generate, [{"role": "user", "content": synth_prompt}], False)

        return {
            "topic": topic,
            "subqueries": subqueries,
            "dossier": dossier,
            "sources": sources,
            "claims": claims,
            "contradictions": contradictions,
            "timestamp": datetime.now().isoformat()
        }
