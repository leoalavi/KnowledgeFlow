"""Stand-ins for a PDF parser that misbehaves on hostile input. Run only as child processes."""

import json
import os
import signal
import sys

from knowledgeflow.processing.pdf import _restrict_process


def main(behaviour: str, limits: dict[str, int]) -> None:
    match behaviour:
        case "hang":
            while True:
                pass
        case "crash":
            # The parent only sees "ended by a signal". SIGKILL has the same effect as SIGSEGV,
            # without a crash report and a "Python quit unexpectedly" window on macOS.
            os.kill(os.getpid(), signal.SIGKILL)
        case "memory":
            _restrict_process(limits)
            try:
                bytearray(2 * limits["memory_bytes"])
            except MemoryError:
                os._exit(3)
        case "output":
            _restrict_process(limits)
            signal.signal(signal.SIGXFSZ, signal.SIG_DFL)
            while True:
                sys.stdout.buffer.write(b"x" * 1024 * 1024)
        case "fault":
            sys.exit(1)
        case "environment":
            print(json.dumps({"pages": sorted(os.environ)}))
        case "noise":
            print("quoted document text", file=sys.stderr)
            print(json.dumps({"pages": ["ok"]}))


if __name__ == "__main__":
    header = json.loads(sys.stdin.buffer.readline())
    main(sys.stdin.buffer.read().decode(), header)
