#!/bin/zsh
set -eu
cd "$(dirname "$0")/../.."
exec .venv/bin/python examples/laruche/launch.py
