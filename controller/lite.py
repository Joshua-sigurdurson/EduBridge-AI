"""Bounded offline hint selection. Only course rules produce student-facing math."""
import ast
import re
from fractions import Fraction

import requests

from .parse import parse_equation
from .stepcheck import _lin, check_step


def hints(problem, last_step="", error=""):
    check = problem["check"]
    var = check["var"]
    left, right = check["lhs"], check["rhs"]
    if last_step and check_step(last_step, var, Fraction(check["answer"]))["status"] == "valid":
        left, right, _ = parse_equation(last_step)
    a, b = _lin(ast.parse(left, mode="eval"), var)
    c, d = _lin(ast.parse(right, mode="eval"), var)
    if not a:
        a, b, c, d = c, d, a, b
    if problem["type"] == "word_problem" and not last_step:
        move = f"What does {var} stand for in the story? Which two quantities are equal?"
    elif a and c:
        move = f"Both sides contain {var}. Which term could you subtract from both sides to leave {var} on just one side?"
    elif b:
        op = "subtract" if b > 0 else "add"
        move = f"How would the equation change if you {op} {abs(b)} on both sides?"
    elif a == 1:
        move = f"Try substituting your expression for {var} in the original equation. Do the two sides agree?"
    elif a.denominator != 1:
        move = f"The coefficient of {var} is {a}. What could you multiply both sides by to make that coefficient 1?"
    else:
        move = f"{var} is multiplied by {a}. Which operation undoes multiplication, and where must you apply it?"
    if error in ("TRANSPOSE", "Change-Side-Change-Sign"):
        move = "Instead of moving a term, write the same operation on both sides. Which terms cancel?"
    elif error == "ARITH":
        move = "Compare your last two lines. Did you use the same operation on both sides? Recheck each calculation separately."
    return {
        "A": move,
        "B": "The equals sign means both sides have the same value. Changing only one side can break that balance. " + move,
        "C": f"A coefficient is the number multiplying a variable. In 3t, it is 3. What multiplies {var} in your equation?",
        "D": "An inverse operation reverses another operation. Addition and subtraction undo each other, as do multiplication and division. " + move,
        "E": f"A variable represents an unknown value. What quantity does {var} represent here?",
    }


def compact_chat(question, hint, history):
    messages = [{"role": "system", "content": (
        "You are a math tutor. Give a brief explanation and ask one question. "
        "Do not solve or give the answer. Use this hint: " + hint)}]
    if len(history) >= 2 and [m["role"] for m in history[-2:]] == ["user", "assistant"]:
        for item in history[-2:]:
            messages.append({"role": item["role"], "content": item["content"][:120]})
    messages.append({"role": "user", "content": question})
    return {"model": "edubridge", "messages": messages, "temperature": 0.2,
            "max_tokens": 96, "chat_template_kwargs": {"enable_thinking": False}}


def classify(url, question):
    payload = {
        "model": "edubridge",
        "messages": [
            {"role": "system", "content": (
                "Match the student question to an example. Output only the letter.\n"
                "A: What step next? Can I add 3? How do I start?\n"
                "B: Why both sides? What does equal mean?\n"
                "C: What is the number in front of x called?\n"
                "D: What does undo mean? How do I reverse an operation?\n"
                "E: What does x stand for? What is the unknown?")},
            {"role": "user", "content": question},
        ],
        "temperature": 0, "max_tokens": 3, "grammar": 'root ::= [ABCDE]',
        "chat_template_kwargs": {"enable_thinking": False},
    }
    response = requests.post(url + "/v1/chat/completions", json=payload, timeout=(1, 8))
    response.raise_for_status()
    body = response.json()
    choice = body["choices"][0]["message"]["content"].strip()
    if choice not in ("A", "B", "C", "D", "E"):
        raise ValueError("Unexpected hint class")
    return choice, body.get("usage", {})


def rule_key(data):
    question = data["message"].strip()
    # No inference for the hint button, common terms or when the model is offline.
    if data.get("hint_only") or re.search(r"\b(add|subtract|divide|multiply|step|start|get going)\b", question, re.I):
        return "A"
    for term, key in [("coefficient", "C"), ("inverse operation", "D"),
                      ("variable", "E"), ("balance", "B"), ("both sides", "B")]:
        if re.search(r"\b" + term + r"\b", question, re.I):
            return key
    return None


def select_hint(problem, data, url=None):
    choices = hints(problem, str(data.get("last_step") or "")[:160], data.get("error"))
    key = rule_key(data)
    if key:
        return choices[key], "rule"
    if url:
        try:
            key, _ = classify(url, data["message"])
            return choices[key], "selector"
        except (requests.RequestException, ValueError, IndexError, KeyError, TypeError, AttributeError):
            pass
    return choices["A"], "rule"
