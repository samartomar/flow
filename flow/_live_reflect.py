"""Offline, single-use text helper. Output goes only to the local preview."""
import re
import sys
from pathlib import Path


def main():
    output, sys.stdout = sys.stdout, sys.stderr
    from mlx_lm import generate, load

    text = sys.stdin.buffer.read().decode()
    model, tokenizer = load(str(Path.cwd()))
    messages = [
        {"role": "system", "content": "Ask one short open-ended question to help someone think "
         "about their goals, priorities or trade-offs. Do not repeat or rephrase their request. "
         "No claims, advice, tools, actions or task updates. Only a question."},
        {"role": "user", "content": text},
    ]
    prompt = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True,
                                           enable_thinking=False)
    result = generate(model, tokenizer, prompt=prompt, max_tokens=48).strip()
    if re.fullmatch(r"[^?!<>\n]{3,159}\?", result):
        print(result, file=output)


if __name__ == "__main__":
    main()
