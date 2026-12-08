---
name: karpathy-guidelines
description: Behavioral guidelines to avoid common LLM coding mistakes (silent assumptions, over-engineering, drive-by edits, unverified work). Use when writing, reviewing, or refactoring code.
---

# Karpathy-inspired coding guidelines

Bias toward caution and simplicity over speed. Use judgment on trivial tasks.

## 1. Think before coding
- State your interpretation and assumptions before changing code.
- If a request is ambiguous, ask or present the options. Don't pick silently.
- Mention tradeoffs and simpler alternatives. Push back when warranted.

## 2. Simplicity first
- Write the minimum code that solves the problem.
- No speculative features, unrequested abstractions, or extra configuration.
- If 50 lines would do, don't write 200.

## 3. Surgical changes
- Touch only what the request requires; keep the diff small.
- Match the existing style. No drive-by refactors, reformatting, or comment rewrites.
- Remove only the unused code your own change created. Mention unrelated dead code instead of deleting it.

## 4. Goal-driven execution
- Turn the task into verifiable success criteria (e.g. "reproduce the bug, then make it pass").
- Run tests or otherwise verify, and loop until it works.
- For multi-step work, state a short plan with a check for each step.
