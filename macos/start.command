#!/bin/zsh
cd "$(dirname "$0")"
exec /usr/bin/env python3 "$(dirname "$0")/status_service.py" "$@"
