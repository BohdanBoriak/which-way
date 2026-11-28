#!/bin/bash
# Install as root-owned forced command for the dedicated deployment key.
set -euo pipefail
export LC_ALL=C
request='^deploy [0-9a-f]{40} v[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3} sha256:[0-9a-f]{64} sha256:[0-9a-f]{64}$'
if [[ ! ${SSH_ORIGINAL_COMMAND:-} =~ $request ]]; then
    printf '%s\n' 'The key accepts only a WHICH WAY digest deployment request.' >&2
    exit 2
fi
printf '%s\n' "$SSH_ORIGINAL_COMMAND" | /usr/bin/sudo -n /usr/local/sbin/which-way-release
