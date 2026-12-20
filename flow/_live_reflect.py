"""Offline text helper. Output goes only to the local preview."""
import json
import re
import sys
from pathlib import Path

_SYSTEM_PROMPT = (
    "Ask one short open-ended question to help someone think about their goals, "
    "priorities or trade-offs. Do not repeat or rephrase their request. "
    "No claims, advice, tools, actions or task updates. Only a question."
)


def _ask(generate, model, tokenizer, text: str) -> str:
    messages = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": text},
    ]
    prompt = tokenizer.apply_chat_template(
        messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
    )
    result = generate(model, tokenizer, prompt=prompt, max_tokens=48).strip()
    if re.fullmatch(r"[^?!<>\n]{3,159}\?", result):
        return result
    return ""


def main():
    output, sys.stdout = sys.stdout, sys.stderr
    from mlx_lm import generate, load

    worker = "--worker" in sys.argv[1:]
    if worker:
        model, tokenizer = load(str(Path.cwd()))
        for line in sys.stdin:
            try:
                text = json.loads(line)
            except ValueError:
                print(json.dumps(""), file=output, flush=True)
                continue
            question = _ask(generate, model, tokenizer, text) if isinstance(text, str) else ""
            print(json.dumps(question), file=output, flush=True)
        return

    text = sys.stdin.buffer.read().decode()
    model, tokenizer = load(str(Path.cwd()))
    question = _ask(generate, model, tokenizer, text)
    if question:
        print(question, file=output)


if __name__ == "__main__":
    main()
