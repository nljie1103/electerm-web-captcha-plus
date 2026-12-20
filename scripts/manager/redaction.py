"""Secret-looking values removed from logs the installer keeps."""

import re

SECRET_LINE = re.compile(
    r'(?i)\b([A-Z0-9_]*(?:PASS|PASSWORD|SECRET|TOKEN|KEY)[A-Z0-9_]*)(\s*[=:]\s*)(\S+)'
)
HEX_SECRET = re.compile(r'\b[a-f0-9]{48,}\b')


def redact(text):
    text = SECRET_LINE.sub(lambda m: m.group(1) + m.group(2) + '[redacted]', text)
    return HEX_SECRET.sub('[redacted]', text)
