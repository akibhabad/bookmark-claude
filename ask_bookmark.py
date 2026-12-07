#!/usr/bin/python3
"""Send highlighted text (from stdin or CLI args) to Claude and update Chrome bookmarks silently."""
import datetime
import getpass
import json
import os
import pathlib
import re
import subprocess
import sys
import textwrap
import urllib.error
import urllib.request

BASE_DIR = pathlib.Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
PROMPT_PATH = BASE_DIR / "prompt.txt"
TOKEN_PATH = BASE_DIR / ".bridge_token"
LOG_PATH = BASE_DIR / "last_run.log"

DEFAULT_CONFIG = {
    "model": "claude-sonnet-5-5",
    "max_tokens": 2500,
    "format_mode": "structured",
    "slots": 10,
    "max_key_chars_per_bookmark": 18,
    "max_text_chars_per_bookmark": 16,
    "key_group_size": 0,
    "prefix_blanks": "none",
    "clear_unused_slots": True,
    "empty_slot_text": "",
    "show_loading_indicator": True,
    "loading_text": "...",
    "copy_to_clipboard": False,
    "port": 47821,
    "keychain_service": "anthropic_api_key",
}


def log(msg: str) -> None:
    try:
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except Exception:
        pass


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception as e:
            log(f"Warning: could not parse config.json: {e}")
    return cfg


def load_system_prompt() -> str:
    if PROMPT_PATH.exists():
        text = PROMPT_PATH.read_text(encoding="utf-8").strip()
        if text:
            return text
    return (
        'Return ONLY valid JSON: {"answers": [{"type": "mcq"|"blank", "value": "..."}]}. '
        'For MCQ use 1-based option digit ("1"-"9"); for blanks use the shortest exact answer.'
    )


def get_api_key(keychain_service: str) -> str:
    env_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if env_key:
        return env_key
    user = os.environ.get("USER") or getpass.getuser()
    res = subprocess.run(
        [
            "security",
            "find-generic-password",
            "-a",
            user,
            "-s",
            keychain_service,
            "-w",
        ],
        capture_output=True,
        text=True,
    )
    return res.stdout.strip()


def read_clipboard() -> str:
    res = subprocess.run(["/usr/bin/pbpaste"], capture_output=True, text=True)
    return res.stdout.strip()


def push_to_chrome(titles: list, port: int, partial: bool = False) -> tuple:
    if not TOKEN_PATH.exists():
        return False, "Bridge token missing (is Chrome open with Bookmark Claude loaded?)"
    token = TOKEN_PATH.read_text(encoding="utf-8").strip()
    payload = json.dumps({"titles": titles, "partial": partial}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/update",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "X-Bridge-Token": token,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return True, body
    except Exception as e:
        return False, str(e)


def truncate(text: str, limit: int) -> str:
    if limit <= 0 or len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip() + "…"


def chunk_string(s: str, width: int) -> list:
    if not s:
        return []
    return [s[i : i + width] for i in range(0, len(s), width)]


def wrap_text_no_ellipsis(text: str, width: int) -> list:
    text = " ".join(text.split())
    if not text:
        return []
    if len(text) <= width:
        return [text]
    return textwrap.wrap(text, width=width, break_long_words=True, break_on_hyphens=False)


def parse_structured_answers(raw_text: str):
    """Extract {"answers": [{"type": ..., "value": ...}]} from Claude's reply, or None."""
    cleaned = raw_text.strip()
    # Strip optional markdown code fences
    fence_match = re.search(r"```(?:json)?\s*(.*?)\s*```", cleaned, re.DOTALL | re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    # Find outermost JSON object or array
    start_obj = cleaned.find("{")
    start_arr = cleaned.find("[")
    if start_obj != -1 and (start_arr == -1 or start_obj < start_arr):
        end = cleaned.rfind("}")
        if end > start_obj:
            cleaned = cleaned[start_obj : end + 1]
    elif start_arr != -1:
        end = cleaned.rfind("]")
        if end > start_arr:
            cleaned = cleaned[start_arr : end + 1]

    try:
        parsed = json.loads(cleaned)
    except Exception:
        return None

    items = parsed.get("answers") if isinstance(parsed, dict) else parsed
    if not isinstance(items, list) or not items:
        return None

    normalized = []
    for item in items:
        if isinstance(item, dict):
            atype = str(item.get("type", "blank")).strip().lower()
            val = str(item.get("value", "")).strip()
            if atype in ("mcq", "mc", "choice", "number", "tf") and re.fullmatch(r"[1-9]", val):
                normalized.append(("mcq", val))
            else:
                normalized.append(("blank", val))
        elif isinstance(item, (str, int)):
            val = str(item).strip()
            if re.fullmatch(r"[1-9]", val):
                normalized.append(("mcq", val))
            else:
                normalized.append(("blank", val))
    return normalized if normalized else None


def pack_structured_titles(answers: list, cfg: dict) -> list:
    """Pack MCQ/blank answers into bookmark titles sized to avoid Chrome '...' truncation.

    - Key stream: 1 char per question in order ('1'-'9' for MCQ, '_' for fill-in-the-blank).
      Chunked across the first bookmark(s) at max_key_chars_per_bookmark.
    - Blank values: each '_' answer placed in subsequent bookmark(s) in exact order,
      wrapped cleanly across adjacent bookmarks if a blank exceeds max_text_chars_per_bookmark.
    """
    slots = max(1, int(cfg.get("slots", 6)))
    key_limit = max(6, int(cfg.get("max_key_chars_per_bookmark", 18)))
    text_limit = max(6, int(cfg.get("max_text_chars_per_bookmark", 16)))
    group_size = max(0, int(cfg.get("key_group_size", 0)))
    prefix_mode = str(cfg.get("prefix_blanks", "none")).lower()
    clear_unused = bool(cfg.get("clear_unused_slots", True))
    empty_text = str(cfg.get("empty_slot_text", ""))

    has_mcq = any(t == "mcq" for t, _ in answers)
    blanks = []
    key_chars = []

    for q_idx, (atype, val) in enumerate(answers, start=1):
        if atype == "mcq":
            key_chars.append(val)
        else:
            key_chars.append("_")
            blanks.append((q_idx, len(blanks) + 1, val))

    # Build key stream bookmarks (skip pure "_" stream if there's only 1 non-MCQ general question)
    titles = []
    if has_mcq or len(answers) > 1:
        raw_key = "".join(key_chars)
        if group_size > 0:
            grouped = " ".join(chunk_string(raw_key, group_size))
            key_chunks = wrap_text_no_ellipsis(grouped, key_limit)
        else:
            key_chunks = chunk_string(raw_key, key_limit)
        titles.extend(key_chunks)

    # Format each fill-in-the-blank answer
    formatted_blanks = []
    for q_idx, b_idx, val in blanks:
        if prefix_mode == "question":
            label = f"{q_idx}:{val}"
        elif prefix_mode == "index":
            label = f"{b_idx}:{val}"
        else:
            label = val
        formatted_blanks.append(label)

    # Place blanks into remaining bookmark slots without Chrome truncation
    remaining_slots = max(0, slots - len(titles))
    if formatted_blanks and remaining_slots > 0:
        # First try 1+ bookmarks per blank (wrapping long blanks cleanly across adjacent slots)
        expanded = []
        for b in formatted_blanks:
            expanded.extend(wrap_text_no_ellipsis(b, text_limit))

        if len(expanded) <= remaining_slots:
            titles.extend(expanded)
        else:
            # Pack multiple short blanks into a slot separated by " · " to fit within remaining_slots
            packed = []
            for b in formatted_blanks:
                parts = wrap_text_no_ellipsis(b, text_limit)
                for p in parts:
                    if packed and len(packed[-1]) + 3 + len(p) <= text_limit:
                        packed[-1] = f"{packed[-1]} · {p}"
                    else:
                        packed.append(p)
            titles.extend(packed[:remaining_slots])

    titles = titles[:slots]
    if clear_unused and len(titles) < slots:
        titles.extend([empty_text] * (slots - len(titles)))
    return titles


def format_plain_titles(raw_text: str, cfg: dict) -> list:
    slots = max(1, int(cfg.get("slots", 6)))
    limit = max(6, int(cfg.get("max_text_chars_per_bookmark", 16)))
    clear_unused = bool(cfg.get("clear_unused_slots", True))
    empty_text = str(cfg.get("empty_slot_text", ""))

    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    if not lines:
        lines = ["(empty)"]

    titles = []
    for line in lines:
        titles.extend(wrap_text_no_ellipsis(line, limit))
        if len(titles) >= slots:
            break

    titles = titles[:slots]
    if clear_unused and len(titles) < slots:
        titles.extend([empty_text] * (slots - len(titles)))
    return titles


def format_titles(raw_text: str, cfg: dict) -> list:
    if str(cfg.get("format_mode", "structured")).lower() == "structured":
        parsed = parse_structured_answers(raw_text)
        if parsed is not None:
            return pack_structured_titles(parsed, cfg)
    return format_plain_titles(raw_text, cfg)


def call_claude(highlighted_text: str, system_prompt: str, api_key: str, cfg: dict) -> str:
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    body = {
        "model": cfg.get("model", "claude-sonnet-5-5"),
        "max_tokens": int(cfg.get("max_tokens", 1024)),
        "system": system_prompt,
        "messages": [{"role": "user", "content": highlighted_text}],
    }
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=json.dumps(body).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        result = json.loads(resp.read().decode("utf-8"))
        blocks = result.get("content", [])
        text_parts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
        return "\n".join(text_parts).strip()


def main():
    args = sys.argv[1:]
    if args and args[0] == "--clipboard":
        highlighted_text = read_clipboard()
    elif args:
        highlighted_text = " ".join(args).strip()
    else:
        highlighted_text = ""
        if not sys.stdin.isatty():
            highlighted_text = sys.stdin.read().strip()
        if not highlighted_text:
            highlighted_text = read_clipboard()

    if not highlighted_text:
        log("No highlighted text or clipboard text found; exiting.")
        sys.exit(0)

    cfg = load_config()
    port = int(cfg.get("port", 47821))

    if cfg.get("show_loading_indicator", True):
        push_to_chrome([str(cfg.get("loading_text", "..."))], port=port, partial=True)

    api_key = get_api_key(str(cfg.get("keychain_service", "anthropic_api_key")))
    if not api_key:
        msg = "Missing API key"
        log(msg)
        push_to_chrome([f"Err: {msg}"], port=port, partial=True)
        sys.exit(1)

    system_prompt = load_system_prompt()

    try:
        answer = call_claude(highlighted_text, system_prompt, api_key, cfg)
        titles = format_titles(answer, cfg)
        ok, res = push_to_chrome(titles, port=port, partial=False)
        if cfg.get("copy_to_clipboard", False):
            subprocess.run(["pbcopy"], text=True, input=answer)
        if not ok:
            log(f"Bridge push failed: {res} | answer={answer!r}")
        else:
            log(f"Updated bookmarks: {titles!r}")
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode("utf-8"))["error"]["message"]
        except Exception:
            detail = str(e)
        log(f"Anthropic HTTP {e.code}: {detail}")
        push_to_chrome([truncate(f"API {e.code}", 16)], port=port, partial=True)
        sys.exit(1)
    except Exception as e:
        log(f"Error: {e}")
        push_to_chrome([truncate(f"Err: {e}", 16)], port=port, partial=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
