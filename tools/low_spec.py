"""Launch EduBridge with a local CPU-only llama-server, or measure one model."""
import argparse
import json
import os
from pathlib import Path
import resource
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DEFAULT_MODEL = ROOT / "models/Qwen3-0.6B-Q4_0.gguf"


def request(url, data=None, timeout=2):
    body = None if data is None else json.dumps(data).encode()
    req = urllib.request.Request(url, body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def benchmark(url, standard, chat):
    from controller.controller import TutorController
    from controller.lite import classify
    tutor = TutorController()
    if not standard and not chat:
        start = time.monotonic()
        choice, usage = classify(url, "Why do I change both sides?")
        print("First selection: %.3fs" % (time.monotonic() - start), choice, usage)
        for q in ("How do I get going?", "What is the number before x?",
                  "What does x represent?", "How do I undo that?"):
            print(q, classify(url, q)[0])
        return
    question = ("(Context: the student is solving 8x = 56, just started. "
                "Be Socratic; never give the final answer.) Why is there an 8 next to x?")
    payload = tutor.build_turn(question)["payload"]
    if chat:
        from controller.lite import compact_chat
        payload = compact_chat("$8x = 56$\nWhy is there an 8 next to x?",
                               "x is multiplied by 8. Which operation undoes multiplication, and where must you apply it?", [])
    payload.update(temperature=0, seed=42, model="edubridge")
    start = time.monotonic()
    result = request(url + "/v1/chat/completions", payload, timeout=300)
    print("First turn: %.2fs" % (time.monotonic() - start), result.get("usage"))
    print(result["choices"][0]["finish_reason"])
    if chat:
        print(result["choices"][0]["message"]["content"])


def serve(url, chat=False):
    os.environ.update(LLAMA_URL=url, EDUBRIDGE_LITE="1", EDUBRIDGE_CHAT="1" if chat else "0")
    import server
    # Exit through the launcher's finally block so the model stops as well.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    server.app.run(host="127.0.0.1", port=5050, debug=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--threads", type=int, default=2)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--rules-only", action="store_true", help="No model process")
    modes.add_argument("--chat", action="store_true", help="Keep free chat with a larger model")
    parser.add_argument("--bench", action="store_true", help="Synthetic question only; no student data")
    modes.add_argument("--standard", action="store_true", help="Benchmark the original app prompt")
    args = parser.parse_args()
    if args.rules_only:
        if args.bench or args.standard:
            parser.error("Benchmarks require a model")
        return serve("")
    if args.standard and not args.bench:
        parser.error("--standard is only for --bench")
    if args.chat and not args.bench and args.model.name in (DEFAULT_MODEL.name, "gemma-3-1b-it-Q4_K_M.gguf"):
        parser.error("These small models failed math checks. Use them only as selectors.")
    if args.threads < 1 or not args.model.is_file():
        parser.error("Check --threads and --model: " + str(args.model))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    cmd = ["llama-server", "-m", str(args.model.resolve()), "--alias", "edubridge",
           "--host", "127.0.0.1", "--port", str(port), "--device", "none",
           "-ngl", "0", "-t", str(args.threads), "-np", "1", "-c", "1024",
           "--no-ui", "--no-slots", "--mmap"]
    if not args.standard:
        cmd.extend(["-b", "64", "-ub", "32", "--cache-ram", "0",
                    "--no-repack", "--threads-http", "2", "--sleep-idle-seconds", "90",
                    "--ctx-checkpoints", "0", "--reasoning", "off",
                    "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0"])
    print("Model: %.1f MiB" % (args.model.stat().st_size / 2**20), flush=True)
    # Keep synthetic benchmarks separate from any actual student profiles.
    with tempfile.TemporaryDirectory() as tmp:
        if args.bench:
            os.environ["EDUBRIDGE_PROFILE_PATH"] = str(Path(tmp) / "edubridge")
        start = time.monotonic()
        proc = subprocess.Popen(cmd)
        try:
            while True:
                if proc.poll() is not None or time.monotonic() - start > 180:
                    raise SystemExit("llama-server failed to start; check version, flags and model.")
                try:
                    request(url + "/health")
                    break
                except OSError:
                    time.sleep(0.2)
            print("Ready in %.2fs" % (time.monotonic() - start), flush=True)
            if args.bench:
                benchmark(url, args.standard, args.chat)
            else:
                serve(url, args.chat)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            if args.bench:
                peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
                print("Model server peak RSS: %.1f MiB" % (peak / (2**20 if sys.platform == "darwin" else 1024)))


if __name__ == "__main__":
    main()
