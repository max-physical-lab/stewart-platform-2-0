#!/bin/bash
echo "size $*" >> "$STUB_EVENTS"
[ -n "${STUB_SIZE_TYPE:-}" ] && echo "$STUB_SIZE_TYPE"
