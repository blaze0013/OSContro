import os
import json
import base64
import logging
import asyncio
from pathlib import Path
from typing import Dict, Any, Optional, List, Callable, Awaitable

import google.genai as genai
from google.genai import types
from dotenv import load_dotenv

try:
    from groq import Groq
except ImportError:  # pragma: no cover
    Groq = None  # type: ignore[assignment]

load_dotenv()

from app.errors import APIError
from app.schemas import AnalyzeResponse

logger = logging.getLogger(__name__)

_PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "analyze.txt"

# Max characters for each context section to keep total prompt under ~20k chars
_README_LIMIT = 2000
_FILE_LIMIT = 1500
_MANIFEST_LIMIT = 1000
_ISSUE_LIMIT = 300
_TREE_LIMIT = 200   # max number of paths to list
_TOTAL_CONTEXT_LIMIT = 18000  # hard cap on serialized context string
_DEFAULT_TIMEOUT_SECONDS = 45.0

_ADC_CREDS = None


def _compress_context(repo_context: Dict[str, Any]) -> Dict[str, Any]:
    """Trim context to stay well within model token limits."""
    tree = repo_context.get("tree", [])
    # Keep only top-level + first 200 paths
    compressed_tree = tree[:_TREE_LIMIT]
    if len(tree) > _TREE_LIMIT:
        compressed_tree.append(f"... ({len(tree) - _TREE_LIMIT} more paths truncated)")

    issues = []
    for issue in repo_context.get("issues", []):
        issues.append({
            "title": issue.get("title", ""),
            "labels": issue.get("labels", []),
            "body": (issue.get("body") or "")[:_ISSUE_LIMIT],
        })

    manifests = {}
    for path, content in repo_context.get("manifests", {}).items():
        manifests[path] = content[:_MANIFEST_LIMIT]

    files = {}
    for path, content in repo_context.get("files", {}).items():
        files[path] = content[:_FILE_LIMIT]

    return {
        "repository": repo_context.get("repository", {}),
        "tree": compressed_tree,
        "readme": (repo_context.get("readme") or "")[:_README_LIMIT],
        "contributing": (repo_context.get("contributing") or "")[:_README_LIMIT],
        "manifests": manifests,
        "files": files,
        "issues": issues,
        "truncated": repo_context.get("truncated", False),
    }


class GemmaService:
    """AI analysis service using Google AI Studio (primary) with optional Groq fallback."""

    def __init__(self):
        api_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip().strip("'\"")
        raw_auth_mode = os.getenv("GENAI_AUTH", "api_key").lower()

        sa_creds = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
        has_sa_file = bool(sa_creds and Path(sa_creds).exists())

        if api_key and (raw_auth_mode == "api_key" or not has_sa_file):
            self.auth_mode = "api_key"
        else:
            self.auth_mode = raw_auth_mode

        model_name = (os.getenv("GEMINI_MODEL") or "").strip()
        if not model_name:
            raise APIError(500, "INTERNAL", "GEMINI_MODEL is not configured")
        if model_name.startswith("models/"):
            model_name = model_name[7:]
        self.model = model_name

        self.groq_api_key = (os.getenv("GROQ_API_KEY") or "").strip().strip("'\"")
        self.groq_model = (os.getenv("GROQ_MODEL") or "").strip()
        self._timeout_seconds = float(os.getenv("LLM_TIMEOUT_SECONDS", _DEFAULT_TIMEOUT_SECONDS))

        if self.auth_mode == "adc":
            import google.auth
            try:
                creds, proj = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
            except Exception as e:
                raise APIError(500, "INTERNAL", f"ADC Auth failed: {e}")

            project_id = proj or os.getenv("FIREBASE_PROJECT_ID") or "oscontro"
            self.client = genai.Client(
                vertexai=True,
                project=project_id,
                location="us-central1",
                credentials=creds,
            )
        elif self.auth_mode == "vertex":
            raise APIError(500, "INTERNAL", "Vertex AI mode is not supported directly. Use 'api_key' or 'adc'.")
        else:
            if not api_key:
                raise APIError(500, "INTERNAL", "GEMINI_API_KEY is not configured")
            # Explicitly set vertexai=False so keys route to Google AI Studio
            self.client = genai.Client(api_key=api_key, vertexai=False)

    def _strip_json(self, text: str) -> str:
        """Strip markdown code fences and extract the outermost JSON object."""
        text = (text or "").strip()
        if text.startswith("```json"):
            text = text[7:]
        elif text.startswith("```"):
            text = text[3:]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]
        return text

    def _parse_json(self, text: str) -> Optional[Dict[str, Any]]:
        cleaned = self._strip_json(text)
        try:
            return json.loads(cleaned)
        except Exception:
            return None

    def _build_contents(
        self,
        prompt: str,
        image_bytes: Optional[bytes],
        mime_type: Optional[str],
    ):
        if image_bytes:
            return [
                types.Part.from_text(text=prompt),
                types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
            ]
        return [prompt]

    def _call_model(self, contents) -> str:
        """Synchronous primary Gemini call executed via asyncio.to_thread."""
        response = self.client.models.generate_content(
            model=self.model, contents=contents
        )
        if response and response.text:
            return response.text
        return ""

    async def _call_primary_async(self, contents) -> str:
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._call_model, contents),
                timeout=self._timeout_seconds,
            )
        except Exception as e:
            raise self._map_error(e, provider="Gemini")

    def _call_groq(self, messages: List[Dict[str, Any]], use_json_mode: bool = True) -> str:
        """Synchronous Groq chat completion call."""
        if Groq is None:
            raise APIError(500, "INTERNAL", "The 'groq' package is not installed")
        client = Groq(api_key=self.groq_api_key, timeout=self._timeout_seconds)
        kwargs: Dict[str, Any] = {
            "model": self.groq_model,
            "messages": messages,
        }
        if use_json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            response = client.chat.completions.create(**kwargs)
        except Exception as e:
            err_str = str(e).lower()
            if use_json_mode and ("response_format" in err_str or "json_object" in err_str):
                kwargs.pop("response_format", None)
                response = client.chat.completions.create(**kwargs)
            else:
                raise
        choices = getattr(response, "choices", None) or []
        if not choices:
            return ""
        content = getattr(choices[0].message, "content", None)
        return content or ""

    async def _call_groq_async(self, messages: List[Dict[str, Any]], use_json_mode: bool = True) -> str:
        return await asyncio.wait_for(
            asyncio.to_thread(self._call_groq, messages, use_json_mode),
            timeout=self._timeout_seconds,
        )

    @staticmethod
    def _extract_status_code(e: Exception) -> Optional[int]:
        for attr in ("code", "status_code"):
            val = getattr(e, attr, None)
            if isinstance(val, int):
                return val
        return None

    @staticmethod
    def _is_image_unsupported_error(e: Exception) -> bool:
        status_code = GemmaService._extract_status_code(e)
        err_str = str(e).lower()
        image_markers = ("image", "vision", "multimodal", "content must be a string", "expected a string", "does not support")
        if status_code in (400, 422) and any(m in err_str for m in image_markers):
            return True
        return "image_url" in err_str or ("image" in err_str and "not support" in err_str)

    @staticmethod
    def _is_fallback_eligible(err: APIError) -> bool:
        """Allow fallback only on 429, 5xx, timeout, or empty/unparseable output."""
        if err.code == "INTERNAL":
            return False
        if err.code == "MODEL_INVALID_OUTPUT":
            return True
        if err.status_code == 429:
            return True
        if 500 <= err.status_code < 600:
            return True
        return False

    @staticmethod
    def _map_error(e: Exception, provider: str = "Gemini") -> APIError:
        """Map SDK/transport errors to our contract APIError."""
        if isinstance(e, APIError):
            return e

        status_code = GemmaService._extract_status_code(e)
        err_str = str(e).lower()

        if isinstance(e, (TimeoutError, asyncio.TimeoutError)) or status_code == 504 or "timeout" in err_str or "timed out" in err_str or "network" in err_str:
            return APIError(504, "MODEL_ERROR", f"Network timeout or connection error to {provider} API", detail=str(e))
        if status_code in (401, 403) or "401" in err_str or "403" in err_str or "unauthenticated" in err_str or "access_token_type_unsupported" in err_str or "api key not valid" in err_str or "invalid api key" in err_str or "permission_denied" in err_str:
            detail = str(e)
            if "ACCESS_TOKEN_TYPE_UNSUPPORTED" in detail:
                detail = "Authentication rejected by Gemini API. Please verify your GEMINI_API_KEY is valid and active in Google AI Studio."
            return APIError(401, "MODEL_ERROR", f"{provider} API rejected the API key/credentials", detail=detail)
        if status_code == 404 or "404" in err_str or "not_found" in err_str or "not found" in err_str:
            return APIError(404, "MODEL_ERROR", f"Model not found; check {provider.upper()}_MODEL", detail=str(e))
        if status_code == 429 or "429" in err_str or "quota" in err_str or "exhausted" in err_str or "rate limit" in err_str:
            return APIError(429, "MODEL_ERROR", f"{provider} API quota or rate limit exceeded", detail=str(e))
        if status_code == 400 or "too large" in err_str or "400" in err_str or "invalid argument" in err_str:
            return APIError(400, "MODEL_ERROR", "Request too large or invalid", detail=str(e))
        if status_code is not None and 500 <= status_code < 600:
            return APIError(status_code, "MODEL_ERROR", f"{provider} API returned a server error", detail=str(e))
        if "finish_reason" in err_str or "blocked" in err_str:
            return APIError(500, "MODEL_ERROR", "Model response was blocked or empty", detail=str(e))
        return APIError(502, "MODEL_ERROR", "The AI model encountered an unexpected error", detail=str(e))

    def validate_evidence(self, data: Dict[str, Any], repo_context: Dict[str, Any]) -> tuple[bool, str]:
        """Validate that every contribution's evidence cites at least one file or issue from the context."""
        tree = set(repo_context.get("tree", []))
        for p in repo_context.get("files", {}).keys():
            tree.add(p)
        for p in repo_context.get("manifests", {}).keys():
            tree.add(p)
        if repo_context.get("readme"):
            tree.add("README.md")
            tree.add("README")
        if repo_context.get("contributing"):
            tree.add("CONTRIBUTING.md")
            tree.add("CONTRIBUTING")

        normalized_paths = {p.strip().lstrip("./").lower() for p in tree if p}
        basenames = {p.split("/")[-1].lower() for p in normalized_paths if p}

        issues = repo_context.get("issues", [])
        has_issues = bool(issues)
        issue_titles = [i.get("title", "").lower() for i in issues if i.get("title")]

        contributions = data.get("contributions", [])
        if not isinstance(contributions, list) or len(contributions) != 3:
            return False, "Expected exactly 3 contributions."

        for idx, contrib in enumerate(contributions):
            evidence_items = contrib.get("evidence", [])
            file_paths = [p.strip().lstrip("./").lower() for p in contrib.get("file_paths", [])]

            has_grounded_evidence = False
            for ev in evidence_items:
                source = ev.get("source", "").strip().lstrip("./").lower()
                detail = ev.get("detail", "").strip().lower()

                if source in normalized_paths or source in basenames:
                    has_grounded_evidence = True
                    break

                if any(p in source for p in normalized_paths if len(p) >= 3):
                    has_grounded_evidence = True
                    break

                if has_issues and ("issue" in source or any(t in detail for t in issue_titles)):
                    has_grounded_evidence = True
                    break

                if any(fp in detail for fp in file_paths if fp in normalized_paths):
                    has_grounded_evidence = True
                    break

            if not has_grounded_evidence:
                title = contrib.get("title", f"Contribution #{idx + 1}")
                return False, f"Contribution '{title}' evidence does not cite a file or issue from the context."

        return True, ""

    async def _parse_validate_or_retry(
        self,
        raw_text: str,
        prompt: str,
        repo_context: Dict[str, Any],
        model_name: str,
        retry_fn: Callable[[str], Awaitable[str]],
        extra_warnings: Optional[List[str]] = None,
        force_no_screenshot: bool = False,
    ) -> AnalyzeResponse:
        """Parse and validate model output, retrying once with a repair prompt on failure."""
        raw_data = self._parse_json(raw_text)
        evidence_error = None
        if raw_data:
            if force_no_screenshot:
                raw_data["screenshot_diagnosis"] = {"available": False}
            valid_evidence, evidence_error = self.validate_evidence(raw_data, repo_context)
            if valid_evidence:
                result = self._finalize_response(
                    raw_data, repo_context, model_name=model_name, extra_warnings=extra_warnings
                )
                if result:
                    return result

        if evidence_error:
            repair_msg = (
                f"Validation failed: {evidence_error}\n"
                "Every contribution in 'contributions' MUST cite at least one real file path or issue present in the context in its 'evidence'.\n"
                "Return ONLY valid raw JSON adhering strictly to the schema."
            )
        else:
            repair_msg = (
                "Your previous output was invalid or did not match the required schema. "
                "Return ONLY valid raw JSON — no markdown, no explanation.\n\n"
                f"Previous output (first 500 chars):\n{(raw_text or '')[:500]}"
            )

        raw_text2 = await retry_fn(prompt + "\n\n" + repair_msg)
        raw_data2 = self._parse_json(raw_text2)
        if raw_data2:
            if force_no_screenshot:
                raw_data2["screenshot_diagnosis"] = {"available": False}
            valid_evidence2, evidence_error2 = self.validate_evidence(raw_data2, repo_context)
            if valid_evidence2:
                result2 = self._finalize_response(
                    raw_data2, repo_context, model_name=model_name, extra_warnings=extra_warnings
                )
                if result2:
                    return result2
            else:
                raise APIError(
                    502,
                    "MODEL_INVALID_OUTPUT",
                    "Model output failed evidence grounding validation",
                    detail=f"Evidence does not reference a file path or issue from context: {evidence_error2}",
                )

        raise APIError(
            502,
            "MODEL_INVALID_OUTPUT",
            "Model returned invalid JSON after two attempts.",
            detail="Output could not be parsed as valid JSON matching schema.",
        )

    def _build_prompt(
        self,
        prompt_template: str,
        small_context: Dict[str, Any],
        has_image: bool,
    ) -> str:
        context_str = json.dumps(small_context, indent=2)
        if len(context_str) > _TOTAL_CONTEXT_LIMIT:
            context_str = context_str[:_TOTAL_CONTEXT_LIMIT] + "\n... [context truncated]"

        if has_image:
            screenshot_str = (
                "SCREENSHOT PROVIDED: An image is attached as the next part. "
                "Analyse it carefully for visible UI bugs per the SCREENSHOT RULES above."
            )
        else:
            screenshot_str = 'SCREENSHOT PROVIDED: None. Set screenshot_diagnosis to {"available": false}.'

        return (
            prompt_template
            .replace("{{repo_context}}", context_str)
            .replace("{{screenshot_context}}", screenshot_str)
        )

    async def _run_primary_analysis(
        self,
        prompt_template: str,
        small_context: Dict[str, Any],
        repo_context: Dict[str, Any],
        image_bytes: Optional[bytes],
        mime_type: Optional[str],
    ) -> AnalyzeResponse:
        prompt = self._build_prompt(prompt_template, small_context, has_image=bool(image_bytes))
        contents = self._build_contents(prompt, image_bytes, mime_type)

        try:
            raw_text = await self._call_primary_async(contents)
        except APIError as err:
            if err.status_code == 400 and "too large" in err.message.lower():
                reduced = dict(small_context)
                reduced["files"] = {}
                reduced["manifests"] = {}
                reduced["truncated"] = True
                prompt = self._build_prompt(prompt_template, reduced, has_image=bool(image_bytes))
                contents = self._build_contents(prompt, image_bytes, mime_type)
                raw_text = await self._call_primary_async(contents)
            else:
                raise

        async def retry_primary(repair_prompt: str) -> str:
            return await self._call_primary_async(self._build_contents(repair_prompt, None, None))

        return await self._parse_validate_or_retry(
            raw_text=raw_text,
            prompt=prompt,
            repo_context=repo_context,
            model_name=self.model,
            retry_fn=retry_primary,
        )

    async def _run_groq_fallback(
        self,
        prompt_template: str,
        small_context: Dict[str, Any],
        repo_context: Dict[str, Any],
        image_bytes: Optional[bytes],
        mime_type: Optional[str],
    ) -> AnalyzeResponse:
        extra_warnings: List[str] = []
        force_no_screenshot = False
        active_prompt = self._build_prompt(prompt_template, small_context, has_image=bool(image_bytes))

        try:
            if image_bytes:
                b64_img = base64.b64encode(image_bytes).decode("ascii")
                data_url = f"data:{mime_type or 'image/png'};base64,{b64_img}"
                messages: List[Dict[str, Any]] = [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": active_prompt},
                            {"type": "image_url", "image_url": {"url": data_url}},
                        ],
                    }
                ]
                try:
                    raw_text = await self._call_groq_async(messages, use_json_mode=False)
                except Exception as img_exc:
                    if self._is_image_unsupported_error(img_exc):
                        force_no_screenshot = True
                        extra_warnings.append("Screenshot was not used because the fallback model does not support image input.")
                        active_prompt = self._build_prompt(prompt_template, small_context, has_image=False)
                        raw_text = await self._call_groq_async(
                            [{"role": "user", "content": active_prompt}],
                            use_json_mode=True,
                        )
                    else:
                        raise
            else:
                raw_text = await self._call_groq_async(
                    [{"role": "user", "content": active_prompt}],
                    use_json_mode=True,
                )

            async def retry_groq(repair_prompt: str) -> str:
                try:
                    return await self._call_groq_async(
                        [{"role": "user", "content": repair_prompt}],
                        use_json_mode=True,
                    )
                except Exception as exc:
                    raise self._map_error(exc, provider="Groq")

            return await self._parse_validate_or_retry(
                raw_text=raw_text,
                prompt=active_prompt,
                repo_context=repo_context,
                model_name=self.groq_model,
                retry_fn=retry_groq,
                extra_warnings=extra_warnings or None,
                force_no_screenshot=force_no_screenshot,
            )
        except Exception as e:
            raise self._map_error(e, provider="Groq")

    async def generate_analysis(
        self,
        repo_context: Dict[str, Any],
        image_bytes: Optional[bytes] = None,
        mime_type: Optional[str] = None,
    ) -> AnalyzeResponse:
        prompt_template = _PROMPT_PATH.read_text(encoding="utf-8")
        small_context = _compress_context(repo_context)

        try:
            result = await self._run_primary_analysis(
                prompt_template=prompt_template,
                small_context=small_context,
                repo_context=repo_context,
                image_bytes=image_bytes,
                mime_type=mime_type,
            )
            logger.info("Analysis answered by provider=gemini model=%s", self.model)
            return result
        except Exception as primary_exc:
            primary_err = self._map_error(primary_exc, provider="Gemini")
            if not self._is_fallback_eligible(primary_err):
                raise primary_err

            if not self.groq_api_key:
                raise primary_err

            if not self.groq_model:
                logger.warning("GROQ_API_KEY is set but GROQ_MODEL is missing; skipping Groq fallback")
                raise primary_err

            logger.warning(
                "Primary provider=gemini model=%s failed (status=%s, code=%s); falling back to provider=groq model=%s",
                self.model,
                primary_err.status_code,
                primary_err.code,
                self.groq_model,
            )
            result = await self._run_groq_fallback(
                prompt_template=prompt_template,
                small_context=small_context,
                repo_context=repo_context,
                image_bytes=image_bytes,
                mime_type=mime_type,
            )
            logger.info("Analysis answered by provider=groq model=%s", self.groq_model)
            return result

    async def plan_files(self, repo_context: Dict[str, Any]) -> List[str]:
        """Round 1: Ask primary model which files it wants to read based on minimal context."""
        small_context = _compress_context(repo_context)
        context_str = json.dumps(small_context, indent=2)
        if len(context_str) > _TOTAL_CONTEXT_LIMIT:
            context_str = context_str[:_TOTAL_CONTEXT_LIMIT] + "\n... [context truncated]"

        prompt = (
            "You are an expert open-source contributor. You need to analyze this repository to find "
            "beginner-friendly contribution opportunities.\n\n"
            "Below is the repository context (metadata, tree, README, issues):\n"
            f"{context_str}\n\n"
            "Respond with ONLY a JSON object in this format:\n"
            "{\"files_to_read\": [\"path/to/file1\", \"path/to/file2\"]}\n\n"
            "Rules:\n"
            "1. Select up to 5 files that will help you understand the architecture or find specific contribution areas.\n"
            "2. Select ONLY from the provided directory tree.\n"
            "3. Return ONLY valid raw JSON."
        )
        contents = self._build_contents(prompt, None, None)
        try:
            raw_text = await self._call_primary_async(contents)
            json_str = self._strip_json(raw_text)
            data = json.loads(json_str)
            return data.get("files_to_read", [])
        except Exception as e:
            logger.error("plan_files error: %s", e)
            return []

    def verify_evidence(self, result: AnalyzeResponse, fetched_files: List[str]) -> AnalyzeResponse:
        """Optional self-check: drop contributions whose evidence relies on un-fetched files."""
        valid_contributions = []
        for c in result.contributions:
            is_valid = True
            for file_path in c.file_paths:
                if "README" not in file_path and "CONTRIBUTING" not in file_path and file_path not in fetched_files:
                    is_valid = False
                    break

            if is_valid:
                valid_contributions.append(c)

        if len(valid_contributions) == 3:
            result.contributions = valid_contributions
        else:
            result.warnings.append("AGENTIC_MODE warning: Some contributions were not perfectly supported by fetched files, but were retained to meet the 3-item contract.")
        return result

    def _finalize_response(
        self,
        data: Dict[str, Any],
        repo_context: Dict[str, Any],
        model_name: Optional[str] = None,
        extra_warnings: Optional[List[str]] = None,
    ) -> Optional[AnalyzeResponse]:
        real_tree = set(repo_context.get("tree", []))

        # Ground truth: always override repository from GitHub metadata
        data["repository"] = repo_context.get("repository", {})

        warnings: list = data.get("warnings", [])
        if not isinstance(warnings, list):
            warnings = []
        if extra_warnings:
            warnings.extend(extra_warnings)

        # --- Verify contribution file_paths ---
        for contrib in data.get("contributions", []):
            bad = [p for p in contrib.get("file_paths", []) if p not in real_tree]
            if bad:
                contrib["paths_verified"] = False
                warnings.append(
                    f"Contribution '{contrib.get('title')}': unverified paths {bad}"
                )
            else:
                contrib["paths_verified"] = True

        # --- Verify screenshot likely_files ---
        sd = data.get("screenshot_diagnosis", {})
        if isinstance(sd, dict) and sd.get("available"):
            verified = [p for p in sd.get("likely_files", []) if p in real_tree]
            dropped = [p for p in sd.get("likely_files", []) if p not in real_tree]
            if dropped:
                warnings.append(
                    f"Screenshot: likely_files not in repo tree removed: {dropped}"
                )
            sd["likely_files"] = verified

        data["warnings"] = list(dict.fromkeys(warnings))

        analyzed_files = list(repo_context.get("files", {}).keys())
        for m in repo_context.get("manifests", {}).keys():
            if m not in analyzed_files:
                analyzed_files.append(m)
        if repo_context.get("readme") and "README.md" not in analyzed_files:
            analyzed_files.append("README.md")
        if repo_context.get("contributing") and "CONTRIBUTING.md" not in analyzed_files:
            analyzed_files.append("CONTRIBUTING.md")

        data["meta"] = {
            "model": model_name or self.model,
            "files_analyzed": analyzed_files,
            "context_truncated": repo_context.get("truncated", False),
            "source": "gemma",
        }

        try:
            return AnalyzeResponse(**data)
        except Exception as e:
            logger.warning("Pydantic validation error: %s", e)
            return None
