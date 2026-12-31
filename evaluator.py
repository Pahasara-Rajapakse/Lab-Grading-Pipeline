import os
import stat
import json
import time
import random
import shutil
import subprocess
from pathlib import Path
from PIL import Image
from google import genai
from google.genai import types

SKIP_DIRS = {
    "node_modules", ".git", ".expo", ".vscode", "android", "ios",
    "dist", "build", "web-build", "__pycache__", ".idea"
}
CODE_EXTS = {".js", ".jsx", ".ts", ".tsx", ".json"}
IMPORTANT_JSON = {"package.json", "app.json"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}

FALLBACK_MODELS = [
    "gemini-3.8-flash",
    "gemini-4-hydrogen"
]

# Tracks (api_key, model) pairs that hit daily quota, 404, or invalid key
EXHAUSTED_DAILY = set()


class AllKeysExhaustedError(Exception):
    """Raised when every provided API key + model has hit its daily limit."""
    pass


def reset_exhausted_keys():
    """Clears exhausted key/model memory (call when new keys are saved)."""
    EXHAUSTED_DAILY.clear()


def _parse_json_response(raw_text: str):
    """Safely parses JSON even if the model wraps it in markdown code fences."""
    text = (raw_text or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return json.loads(text)


def call_gemini_with_fallback(
    api_keys: list[str],
    primary_model: str,
    contents,
    config,
    max_rounds: int = 4,
    status_callback=None
):
    """Rotates across multiple API keys and fallback models without crashing on 429/503."""
    keys_to_try = [k.strip() for k in api_keys if k.strip()]
    if not keys_to_try:
        raise ValueError("No valid API keys provided.")

    models_to_try = [primary_model] + [m for m in FALLBACK_MODELS if m != primary_model]
    last_error = None

    for round_idx in range(max_rounds):
        any_available = False

        for key_idx, key in enumerate(keys_to_try, start=1):
            client = genai.Client(api_key=key)

            for model in models_to_try:
                pair = (key, model)
                if pair in EXHAUSTED_DAILY:
                    continue

                any_available = True
                try:
                    return client.models.generate_content(
                        model=model,
                        contents=contents,
                        config=config
                    )
                except Exception as e:
                    last_error = e
                    err_str = str(e)

                    # Model doesn't exist -> retire this key+model pair
                    if "404" in err_str or "NOT_FOUND" in err_str:
                        EXHAUSTED_DAILY.add(pair)
                        continue

                    # Daily quota exhausted -> retire this key+model and switch immediately
                    if "PerDay" in err_str or "requests per day" in err_str.lower():
                        EXHAUSTED_DAILY.add(pair)
                        if status_callback:
                            status_callback(f"🚫 Key #{key_idx} hit daily limit on `{model}`. Switching...")
                        continue

                    # Invalid API key -> retire this key across all models
                    if "API_KEY_INVALID" in err_str or "API key not valid" in err_str:
                        for m in models_to_try:
                            EXHAUSTED_DAILY.add((key, m))
                        if status_callback:
                            status_callback(f"❌ Key #{key_idx} is invalid. Skipping...")
                        break

                    # Temporary 503 overload or per-minute 429 -> try next key/model
                    if "503" in err_str or "429" in err_str or "UNAVAILABLE" in err_str:
                        if status_callback:
                            status_callback(f"⚡ Key #{key_idx} (`{model}`) busy. Trying next...")
                        continue

                    raise e

        if not any_available:
            raise AllKeysExhaustedError(
                "All API keys and models have reached their daily quota. Add another key or resume tomorrow."
            )

        # All available keys hit temporary 503 / per-minute 429 -> back off before next round
        if round_idx < max_rounds - 1:
            wait_sec = min(15 * (2 ** round_idx), 90) + random.randint(2, 8)
            if status_callback:
                status_callback(
                    f"⏳ All keys temporarily busy. Waiting {wait_sec}s (retry {round_idx + 2}/{max_rounds})..."
                )
            time.sleep(wait_sec)

    raise RuntimeError(f"Temporary errors persisted after {max_rounds} rounds. Last error: {last_error}")


def _handle_remove_readonly(func, path, exc_info):
    """Fixes Windows PermissionError when deleting read-only .git files."""
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except Exception:
        pass


def safe_rmtree(path: str):
    if os.path.exists(path):
        shutil.rmtree(path, onerror=_handle_remove_readonly)


def extract_project_code(folder_path: str, max_chars: int = 45000) -> str:
    """Extracts core code files while skipping unnecessary folders."""
    collected = []
    total_chars = 0

    for root, dirs, files in os.walk(folder_path):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fname in sorted(files):
            ext = Path(fname).suffix.lower()
            if ext not in CODE_EXTS:
                continue
            if ext == ".json" and fname not in IMPORTANT_JSON:
                continue

            fpath = os.path.join(root, fname)
            rel_path = os.path.relpath(fpath, folder_path)
            try:
                with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
                block = f"\n--- FILE: {rel_path} ---\n{content}\n"
                if total_chars + len(block) > max_chars:
                    collected.append(f"\n--- FILE: {rel_path} (TRUNCATED DUE TO SIZE) ---\n")
                    break
                collected.append(block)
                total_chars += len(block)
            except Exception:
                continue

    return "".join(collected) if collected else "NO_CODE_FILES_FOUND"


def extract_readme(folder_path: str) -> str:
    """Finds and reads README.md from root, or falls back to nested project folders."""
    readme_names = {"readme.md", "readme.txt", "readme"}

    # 1. Check root first
    for fname in os.listdir(folder_path):
        if fname.lower() in readme_names:
            fpath = os.path.join(folder_path, fname)
            try:
                with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                    return f.read()[:6000]
            except Exception:
                return "README_READ_ERROR"

    # 2. Fallback: shallow search inside subfolders (e.g., FortuneTeller/README.md)
    for root, dirs, files in os.walk(folder_path):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        depth = os.path.relpath(root, folder_path).count(os.sep)
        if depth > 2:
            continue
        for fname in files:
            if fname.lower() in readme_names:
                fpath = os.path.join(root, fname)
                try:
                    with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                        return f.read()[:6000]
                except Exception:
                    return "README_READ_ERROR"

    return "NO_README_FOUND"


def extract_git_history(folder_path: str, max_commits: int = 30) -> str:
    """Extracts commit count, timestamps, messages, and file/line change stats."""
    try:
        count_res = subprocess.run(
            ["git", "rev-list", "--count", "HEAD"],
            cwd=folder_path, capture_output=True, text=True, timeout=15
        )
        total_commits = count_res.stdout.strip() or "0"

        log_res = subprocess.run(
            [
                "git", "log", f"-n {max_commits}",
                "--shortstat",
                "--pretty=format:COMMIT | %h | %ad | %s",
                "--date=format:%Y-%m-%d %H:%M"
            ],
            cwd=folder_path, capture_output=True, text=True, timeout=15
        )
        return f"TOTAL COMMITS: {total_commits}\n\n{log_res.stdout.strip()}"
    except Exception as e:
        return f"GIT_LOG_ERROR: {str(e)}"


def find_screenshots(folder_path: str, max_images: int = 3) -> list:
    """Finds up to 3 screenshots and copies them into memory to avoid Windows file locks."""
    images = []
    for root, dirs, files in os.walk(folder_path):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        folder_lower = os.path.basename(root).lower()
        if any(k in folder_lower for k in ["output", "screen", "screenshot", "demo"]):
            for fname in sorted(files):
                if Path(fname).suffix.lower() in IMAGE_EXTS:
                    try:
                        with Image.open(os.path.join(root, fname)) as img:
                            img.thumbnail((800, 800))
                            images.append(img.copy())
                        if len(images) >= max_images:
                            return images
                    except Exception:
                        continue
    return images


def check_repo_accessible(repo_url: str) -> tuple[bool, str]:
    """Checks if the GitHub repo is valid and public using git ls-remote."""
    if not repo_url or not str(repo_url).strip().startswith("http"):
        return False, "Invalid URL"
    try:
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        res = subprocess.run(
            ["git", "ls-remote", repo_url.strip()],
            capture_output=True, text=True, timeout=20, env=env
        )
        if res.returncode == 0:
            return True, "Accessible"
        return False, "Private or Not Found"
    except subprocess.TimeoutExpired:
        return False, "Connection Timeout"
    except Exception as e:
        return False, str(e)


def generate_rubric_from_answer(
    api_keys: list[str],
    answer_folder: str,
    model_name: str = "gemini-3.8-flash",
    lab_sheet_bytes: bytes = None,
    readme_marks: int = 15,
    git_marks: int = 10,
    status_callback=None
) -> list[dict]:
    """Generates a 100-mark JSON rubric from the reference project and optional lab sheet PDF."""
    code_text = extract_project_code(answer_folder)
    code_marks = 100 - readme_marks - git_marks

    prompt = f"""
You are a strict university Mobile Application Development (React Native / Expo) lecturer.
Analyze strictly the provided Reference Answer Project (and Lab Sheet if attached) and generate a structured grading rubric totaling EXACTLY 100 marks.

Allocate marks as follows:
1. Core App Features, UI, & Code Quality: Exactly {code_marks} marks (split across 4-6 clear, specific criteria based on the reference project).
2. README.md Documentation Quality: Exactly {readme_marks} marks (ID: "R_README"). Must check that the student replaced the default Expo boilerplate README with project-specific documentation (app overview, features, setup steps, or screenshots).
3. Authentic Git Version Control Discipline: Exactly {git_marks} marks (ID: "R_GIT"). Must check for genuine incremental commits over time with meaningful messages—penalizing 1-2 bulk dump commits or fake/trivial 1-line padding commits made minutes apart.

Return ONLY a valid JSON array of objects with this exact schema:
[
  {{
    "id": "R1",
    "category": "Code",
    "criteria": "Clear description of what to check",
    "max_marks": 20
  }}
]
"""
    contents = [prompt, f"REFERENCE ANSWER PROJECT CODE:\n{code_text}"]
    if lab_sheet_bytes:
        contents.append(
            types.Part.from_bytes(data=lab_sheet_bytes, mime_type="application/pdf")
        )

    response = call_gemini_with_fallback(
        api_keys=api_keys,
        primary_model=model_name,
        contents=contents,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.2
        ),
        status_callback=status_callback
    )
    return _parse_json_response(response.text)


def evaluate_student_repo(
    api_keys: list[str],
    index_no: str,
    repo_url: str,
    rubric: list[dict],
    work_dir: str = "student_submissions",
    model_name: str = "gemini-3.8-flash",
    cleanup: bool = True,
    status_callback=None
) -> dict:
    """Clones and evaluates a single student's repo against the rubric."""
    accessible, status_msg = check_repo_accessible(repo_url)
    if not accessible:
        return {
            "Index No": index_no,
            "Repo URL": repo_url,
            "Status": f"Failed ({status_msg})",
            "Total Marks": 0,
            "README Status": "N/A",
            "Git Discipline": "N/A",
            "Feedback": f"Repository could not be accessed: {status_msg}",
            "Breakdown": "{}"
        }

    os.makedirs(work_dir, exist_ok=True)
    safe_id = str(index_no).replace("/", "_").replace("\\", "_").replace(":", "_")
    student_dir = os.path.join(work_dir, safe_id)
    safe_rmtree(student_dir)

    try:
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        clone_res = subprocess.run(
            ["git", "clone", repo_url.strip(), student_dir],
            capture_output=True, text=True, timeout=60, env=env
        )
        if clone_res.returncode != 0:
            return {
                "Index No": index_no,
                "Repo URL": repo_url,
                "Status": "Clone Failed",
                "Total Marks": 0,
                "README Status": "N/A",
                "Git Discipline": "N/A",
                "Feedback": clone_res.stderr[:200],
                "Breakdown": "{}"
            }

        code_text = extract_project_code(student_dir)
        readme_text = extract_readme(student_dir)
        git_history = extract_git_history(student_dir)
        screenshots = find_screenshots(student_dir)

        prompt = f"""
You are an expert and strict Mobile Application Development (React Native / Expo) grader.
Evaluate the student's submission strictly against the provided RUBRIC.

SPECIAL GRADING RULES:
1. README.md: If the README is missing OR still contains the default Expo boilerplate ("Welcome to your Expo app", "Get started", "npx create-expo-app") without meaningful student-written project details, award 0 or very low marks for the README criterion.
2. Git Commits: Inspect the timestamps, commit messages, and line change stats carefully:
   - If the entire project was dumped in 1-2 commits -> penalize heavily.
   - If there are fake/padding commits (e.g., meaningless messages like "asd", "update", "fix" with 1-2 line changes made minutes apart just to inflate commit count) -> flag as "Suspicious/Fake Commits" and penalize.
   - Reward genuine incremental progress with clear commit messages.
3. Code & Features: Check actual implementation logic, not just file names. If screenshots are attached, verify UI output matches the app.

RUBRIC:
{json.dumps(rubric, indent=2)}

Return ONLY a valid JSON object with this exact structure:
{{
  "criteria_scores": [
    {{
      "id": "R1",
      "awarded": 15,
      "max_marks": 20,
      "status": "Pass | Partial | Fail",
      "reason": "Short specific reason"
    }}
  ],
  "total_marks": 75,
  "readme_status": "Updated | Default Expo Boilerplate | Missing",
  "git_discipline": "Genuine Incremental | Bulk Dump (1-2 Commits) | Suspicious/Fake Commits",
  "overall_feedback": "2-3 concise sentences summarizing strengths and why marks were deducted."
}}
"""
        contents = [
            prompt,
            f"--- STUDENT README.md ---\n{readme_text}",
            f"--- STUDENT GIT HISTORY ---\n{git_history}",
            f"--- STUDENT SOURCE CODE ---\n{code_text}"
        ]
        contents.extend(screenshots)

        response = call_gemini_with_fallback(
            api_keys=api_keys,
            primary_model=model_name,
            contents=contents,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1
            ),
            status_callback=status_callback
        )
        result_json = _parse_json_response(response.text)

        criteria_scores = result_json.get("criteria_scores", [])
        # Calculate total in Python so it always matches the breakdown
        computed_total = sum(float(item.get("awarded", 0)) for item in criteria_scores)
        computed_total = int(computed_total) if computed_total.is_integer() else round(computed_total, 2)

        breakdown_dict = {
            item["id"]: f"{item['awarded']}/{item['max_marks']} ({item['status']})"
            for item in criteria_scores
        }

        row = {
            "Index No": index_no,
            "Repo URL": repo_url,
            "Status": "Graded",
            "Total Marks": computed_total,
            "README Status": result_json.get("readme_status", "Unknown"),
            "Git Discipline": result_json.get("git_discipline", "Unknown"),
            "Feedback": result_json.get("overall_feedback", ""),
            "Breakdown": json.dumps(breakdown_dict)
        }
        for item in criteria_scores:
            row[f"{item['id']} ({item['max_marks']})"] = item["awarded"]

        return row

    finally:
        if cleanup:
            safe_rmtree(student_dir)