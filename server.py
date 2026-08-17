"""
需求发现看板 - 后端服务脚本
提供 HTTP 服务，托管前端页面和 JSON 数据。
新增 REST API 路由：M1/M2/M3 模块调用与全链路 pipeline。
"""
import http.server
import json
import os
import re
from pathlib import Path

PORT = 8769
HOST = "127.0.0.1"
WORK_DIR = Path(__file__).parent
DATA_FILE = WORK_DIR / "data" / "raw_complaints.json"

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".md": "text/markdown; charset=utf-8",
}


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WORK_DIR), **kwargs)

    # ── 辅助方法 ──────────────────────────────────────────────

    def _get_config(self):
        """从 pipeline.py 中读取 DeepSeek Key，构造 Config 对象。"""
        old_file = WORK_DIR / "pipeline.py"
        key = ""
        if old_file.exists():
            content = old_file.read_text(encoding="utf-8")
            m = re.search(r'DEEPSEEK_KEY\s*=\s*"([^"]+)"', content)
            if m:
                key = m.group(1)
        from pipeline.config import Config
        return Config(deepseek_key=key, prompt_dir=WORK_DIR / "prompts")

    def _json_response(self, data, status=200):
        """发送 JSON 响应（含 CORS 头）。"""
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))

    # ── M1: RedditCollector ──────────────────────────────────

    def _run_m1(self, data: dict) -> dict:
        """搜索 Reddit 帖子。"""
        keywords = data.get("keywords", "")
        if not keywords:
            return {"error": "keywords required"}
        config = self._get_config()
        from pipeline.modules.reddit_collector import collect_reddit
        posts = collect_reddit(keywords, config=config)
        return {
            "count": len(posts),
            "posts": [
                {
                    "title": p.title,
                    "url": p.url,
                    "subreddit": p.subreddit,
                    "score": p.score,
                    "comments_count": p.comments_count,
                    "body": p.body[:500],
                    "comments_count_parsed": len(p.comments),
                }
                for p in posts
            ],
        }

    # ── M2: KeywordExpander ─────────────────────────────────

    def _run_m2(self, data: dict) -> dict:
        """从种子词扩展出分类关键词集合。"""
        seed = data.get("seed", "")
        context = data.get("context", "")
        if not seed:
            return {"error": "seed required"}
        config = self._get_config()
        from pipeline.modules.keyword_expander import expand_keywords
        result = expand_keywords(seed, context, config=config)
        return {
            "pain_signals": result.pain_signals,
            "demand_signals": result.demand_signals,
            "intent_signals": result.intent_signals,
            "competitor_signals": result.competitor_signals,
            "broad_keywords": result.broad_keywords,
        }

    # ── M7: KnowledgeService ────────────────────────────────

    def _run_m7(self, data: dict) -> dict:
        """查询知识库中的类似案例、渠道和工具链。"""
        from pipeline.modules.knowledge_service import query_knowledge
        return query_knowledge(product_type=data.get("product_type", ""))

    # ── M8: CaseDiscoverer ──────────────────────────────────

    def _run_m8(self, data: dict) -> dict:
        """发现新的 vibecoding 成功案例。"""
        from pipeline.modules.case_discoverer import discover_cases
        return discover_cases(
            min_revenue=data.get("min_revenue", 5000),
            max_results=data.get("max_results", 5),
        )

    # ── M3: NeedInverter ────────────────────────────────────

    def _run_m3(self, data: dict) -> dict:
        """根因分析：从产品描述提取核心需求。"""
        description = data.get("description", "")
        title = data.get("title", "")
        if not description:
            return {"error": "description required"}
        config = self._get_config()
        from pipeline.modules.need_inverter import analyze_need
        clue = analyze_need(description, title=title, config=config)
        return {
            "need": clue.need,
            "constraint": clue.constraint,
            "persona": clue.persona,
            "angle": clue.angle,
            "confidence": round(clue.confidence, 1),
            "keywords": clue.keywords[:10] if clue.keywords else [],
            "audience_estimate": clue.audience_estimate,
        }

    # ── 全链路 Pipeline ─────────────────────────────────────

    def _run_pipeline(self, data: dict) -> dict:
        """M2 → M1 → M3 全链路分析。"""
        description = data.get("description", "")
        title = data.get("title", "")
        if not description:
            return {"error": "description required"}
        config = self._get_config()

        # M2: keyword expansion
        from pipeline.modules.keyword_expander import expand_keywords
        ke = expand_keywords(title or description[:60], description, config=config)

        # M1: search reddit (using broad keywords)
        from pipeline.modules.reddit_collector import collect_reddit
        all_kw = ke.pain_signals + ke.demand_signals + ke.broad_keywords
        posts = collect_reddit(all_kw[:5], config=config)

        # M3: need analysis
        from pipeline.modules.need_inverter import analyze_need
        clue = analyze_need(description, title=title, config=config)

        return {
            "keywords": {
                "pain_signals": ke.pain_signals[:5],
                "demand_signals": ke.demand_signals[:5],
                "broad_keywords": ke.broad_keywords[:5],
            },
            "reddit_posts": len(posts),
            "need_analysis": {
                "need": clue.need,
                "constraint": clue.constraint,
                "angle": clue.angle,
                "confidence": round(clue.confidence, 1),
            },
        }

    # ── HTTP 方法 ────────────────────────────────────────────

    def do_OPTIONS(self):
        """处理 CORS 预检请求。"""
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

    def do_GET(self):
        """GET 路由分发：/api/* 走 API，其余走静态文件服务。"""
        path = self.path

        if path == "/api/modules":
            self._json_response({
                "modules": {
                    "M1": {
                        "name": "RedditCollector",
                        "description": "Search Reddit posts",
                        "endpoint": "POST /api/modules/M1",
                    },
                    "M2": {
                        "name": "KeywordExpander",
                        "description": "Expand search keywords",
                        "endpoint": "POST /api/modules/M2",
                    },
                    "M3": {
                        "name": "NeedInverter",
                        "description": "Root need analysis",
                        "endpoint": "POST /api/modules/M3",
                    },
                    "M4": {
                        "name": "BenchmarkAnalyzer",
                        "description": "Competitive landscape research",
                        "endpoint": "POST /api/modules/M4",
                    },
                    "M5": {
                        "name": "SolutionGenerator",
                        "description": "Generate solution directions",
                        "endpoint": "POST /api/modules/M5",
                    },
                    "M6": {
                        "name": "GrillValidator",
                        "description": "Multi-round solution validation",
                        "endpoint": "POST /api/modules/M6",
                    },
                    "M7": {
                        "name": "KnowledgeService",
                        "description": "Query knowledge base for similar cases",
                        "endpoint": "POST /api/modules/M7",
                    },
                    "M8": {
                        "name": "CaseDiscoverer",
                        "description": "Discover new vibecoding success cases",
                        "endpoint": "POST /api/modules/M8",
                    },
                    "pipeline": {
                        "name": "FullPipeline",
                        "description": "M1+M2+M3+M4+M5+M6 full analysis",
                        "endpoint": "POST /api/pipeline",
                    },
                }
            })
        elif path == "/api/health":
            self._json_response({"status": "ok", "version": "0.1.0"})
        elif path.startswith("/api/"):
            self._json_response({"error": "not found"}, status=404)
        else:
            # 非 API 请求走原来的静态文件逻辑
            super().do_GET()

    def do_POST(self):
        """POST 路由分发：读取 body → 路由 → JSON 响应。"""
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length)
        data = json.loads(body) if body else {}

        path = self.path
        if path == "/api/modules/M1":
            result = self._run_m1(data)
            self._json_response(result)
        elif path == "/api/modules/M2":
            result = self._run_m2(data)
            self._json_response(result)
        elif path == "/api/modules/M3":
            result = self._run_m3(data)
            self._json_response(result)
        elif path == "/api/pipeline":
            result = self._run_pipeline(data)
            self._json_response(result)
        elif path == "/api/modules/M7":
            result = self._run_m7(data)
            self._json_response(result)
        elif path == "/api/modules/M8":
            result = self._run_m8(data)
            self._json_response(result)
        else:
            self._json_response({"error": "not found"}, status=404)

    def send_head(self):
        """覆盖父类 send_head，拦截 JSON 数据请求。"""
        path = self.translate_path(self.path)
        if self.path.endswith("raw_complaints.json") and DATA_FILE.exists():
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            with open(DATA_FILE, "rb") as f:
                self.wfile.write(f.read())
            return None
        return super().send_head()

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()


if __name__ == "__main__":
    print(f"🚀 需求发现看板服务")
    print(f"   地址: http://{HOST}:{PORT}/index.html")
    print(f"   数据: {DATA_FILE}")
    print(f"   API:  http://{HOST}:{PORT}/api/health")
    print(f"   按 Ctrl+C 停止")
    server = http.server.HTTPServer((HOST, PORT), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
        server.server_close()
