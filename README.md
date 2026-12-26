# EduBridge

**An offline algebra tutor for students who have access to lessons but little access to one-on-one help.**

I started EduBridge with a question: if a student downloads a lesson at school and gets stuck at home, who can help with the next step?

I'm a high school student building a tutor that could run on a secondhand laptop without a reliable internet connection. The hardest design decision so far has been deciding which parts of tutoring should rely on a language model. In EduBridge, a local model can help explain a concept, but a separate math engine checks each equation.

**Status:** Working web prototype with six lesson topics and 26 practice problems. Testing on older x86 laptops and evaluating learning outcomes are still ahead. This repository is a public snapshot of the prototype, not the full development history.

## One mistake, two ways forward

For `8x = 56`, a student enters `x = 56 - 8`. The checker detects that this changes the solution and flags a likely confusion between subtraction and division. When the student asks for help, the tutor asks which operation undoes multiplication.

![EduBridge flags the subtraction step, tips the balance, and offers a guiding question beside the student's work.](docs/images/equation-feedback.png)

*Actual prototype, running locally in rules-only mode. No model generated the hint shown here.*

The student can go straight to `x = 7` or try `4x = 28` first. Both paths work. The checker accepts the second equation as a valid step and waits for the student to isolate the variable.

## Try it locally

The included lesson runs without a model, cloud account, or video download. On macOS or Linux, use Git and Python 3.10+ with an internet connection for the initial setup:

```sh
git clone https://github.com/Joshua-sigurdurson/EduBridge-AI.git
cd EduBridge-AI
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export EDUBRIDGE_PROFILE_PATH="$(mktemp -d)/edubridge"
python tools/low_spec.py --rules-only
```

Open [localhost:5050](http://127.0.0.1:5050) in a fresh private browser window. Choose **Resume**, then **Practice**. Try the three steps above in order, selecting **Check** after each one. Choose **Stuck** after the first attempt to reproduce the hint. Stop the server with Ctrl+C.

The temporary profile path keeps the demo separate from attached student drives. Use fictional data only. The browser still stores some progress locally, and switching users on a shared machine is not yet fully isolated.

For local model setup, hardware requirements under investigation, and benchmark commands, see [Running on limited hardware](LOW-SPEC.md). Model weights and third-party video collections are not included.

## How it works

| Component | Design decision |
| --- | --- |
| [Equation checker](controller/stepcheck.py) | Reduces each side of a supported linear equation to `ax + b` using rational arithmetic. Compares its solution with the problem's target, without requiring a fixed sequence of steps. |
| [Error diagnosis](controller/diagnose.py) | Replays common mistakes to see which could explain a wrong answer. A match suggests a misconception; it cannot prove what the student was thinking. |
| [Local tutoring](controller/lite.py) | Uses rule-based hints for common questions. Optional modes either select from a small set of hints or generate a short explanation with a local model. |
| [Lesson content](courses/course-one-step-equations.json) | Connects worked examples and practice problems to prompts asking students to explain an idea in their own words. Teach-back checks use keywords, not a measure of comprehension. |
| [Review scheduling](controller/profile.py) | Records errors and schedules concepts for review when a profile is available. Connecting every review action to the right follow-up problem is still in progress. |

## What the hardware experiments taught me

One small model told me that subtraction undoes multiplication. It fit the memory budget, but the explanation was wrong. That result is why the smallest model in the experimental mode can only select a hint, and why the checker works even when no model is running.

I also compared two configurations of the same Gemma 4 E2B model on one question about `8x = 56`:

| Configuration | Model process peak RSS | Time to complete reply |
| --- | ---: | ---: |
| Original prompt and buffers | 5,053.5 MiB | 16.43 s |
| Compact prompt and smaller buffers | 3,647.4 MiB | 2.64 s |

This was a single CPU-only comparison on an Apple M4 Pro with 24 GiB of memory. The compact run processed fewer input and output tokens. These figures exclude the operating system and browser, and do not establish performance on a 4 GB laptop. [Experiment details and limitations](LOW-SPEC.md#reproduce)

## Verification and next steps

With the virtual environment active, run:

```sh
python tools/test_engine.py
python tools/test_low_spec.py
```

The tests cover alternate solution paths, common errors, malformed steps, the bundled answers, and fallback behavior when inference is unavailable.

My next hardware test is a disconnected session on refurbished 4 GB and 8 GB x86 laptops, measuring response times and memory pressure with the browser open. Before a student pilot, I also need to verify that switching USB profiles leaves no student progress behind on the shared computer.

The educational question I want to test is simple: **after seeing a hint, can a student solve a similar problem without it?**

## Credits

- The [equation practice set](courses/g6-u6-l4-solving-equations.json) adapts [Open Up Resources / Illustrative Mathematics 6-8 Math, first edition, Grade 6, Unit 6, Lesson 4](https://access.openupresources.org/curricula/our6-8math-v1/6/teachers/6/4.html) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The prototype adds machine-readable checks, feedback and additional practice.
- [KaTeX](https://katex.org/) renders math offline. Its [license](web/vendor/katex/LICENSE) is included.
- The curriculum index references Khan Academy content on Kolibri. Videos, language model weights, and the optional [MalruleLib](https://github.com/sonkar-lab/malrulelib) dependency are not bundled.
