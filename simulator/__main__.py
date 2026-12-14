"""Start the simulator: python -m simulator [--port 5055]"""

import argparse

from simulator.app import HOST, create_app

DEFAULT_PORT = 5055


def main() -> None:
    parser = argparse.ArgumentParser(description="Fictional dealership test simulator.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()

    # The host is deliberately not configurable: loopback only.
    print(f"Simulator running at http://{HOST}:{args.port}/  (Ctrl+C to stop)")
    create_app().run(host=HOST, port=args.port, debug=False)


if __name__ == "__main__":
    main()
