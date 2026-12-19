"""Inline thinking is taken out of a reply, but never out of code the model writes (live 2026-11-22: a step
building a prompt with an empty thinking block reached the sandbox as `THINK = "`)."""
from jevh.llm import split_thinking

FENCE = "```"


def test_leading_thinking_is_removed():
    text, inline = split_thinking("<think>plan it</think>\nDone.")
    assert text.strip() == "Done."
    assert "plan it" in inline


def test_tags_inside_code_are_kept():
    code = f'{FENCE}python\nTHINK = "<think>\\n\\n</think>\\n\\n"\nprint(len(THINK))\n{FENCE}'
    text, inline = split_thinking("<think>write the helper</think>\n" + code)
    assert 'THINK = "<think>\\n\\n</think>\\n\\n"' in text
    assert "write the helper" in inline and "THINK =" not in inline


def test_leading_thinking_with_a_fence_inside_does_not_leak():
    raw = f"<think>maybe {FENCE}python\nx = 1\n{FENCE} no</think>\n{FENCE}python\nprint(2)\n{FENCE}"
    text, inline = split_thinking(raw)
    assert "x = 1" not in text and "print(2)" in text
    assert "x = 1" in inline


def test_unclosed_fence_keeps_its_tags():
    text, _ = split_thinking(f'{FENCE}python\ns = "<think>a</think>"')
    assert '<think>a</think>' in text


def test_later_thinking_outside_code_is_still_removed():
    text, inline = split_thinking("Step one.\n<think>hmm</think>\nStep two.")
    assert "hmm" not in text and "Step two." in text and "hmm" in inline


def test_plain_reply_untouched():
    assert split_thinking("Just an answer.") == ("Just an answer.", "")
