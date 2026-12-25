"""Secret-looking values removed from every log that is kept or shown.

redact() works on any piece of text, line by line included. It recognizes
values by their name (SERVER_PASS=…, "TURNSTILE_SECRET_KEY": "…",
Authorization: …, Cookie: …, ?token=…) and by their form (long hexadecimal
or base64 strings, JWTs, otpauth:// addresses, credentials in a URL). Names
stay readable; a value that merely looks secret is removed as well.
"""

import re

MASK = '[redacted]'
WORDS = (
    'PASS|PASSWORD|PASSWD|PWD|PASSPHRASE|SECRET|TOKEN|KEY|CREDENTIAL|CREDENTIALS|COOKIE|SESSION'
    '|OTP|TOTP|RECOVERY'
)
# NAME=value, NAME: value and "NAME": "value" (JSON, YAML, dotenv, headers).
NAMED = re.compile(
    r'(?i)(["\']?\b[A-Z0-9_.-]*(?:' + WORDS + r')[A-Z0-9_]*["\']?\s*[=:]\s*)'
    r'("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|[^\s,;&}\])]+)'
)
# A line that is nothing but one assignment (dotenv, YAML): all of the rest is
# the value, spaces included. Several assignments on a line are taken one by one.
ASSIGNED = re.compile(
    r'(?m)^(\s*(?:-\s+|export\s+)?["\']?[A-Z0-9_]*(?:'
    + WORDS
    + r')[A-Z0-9_]*\s*[=:]\s*)(?=\S)(?!.*\s[\w.-]+\s*[=:])(.+)$'
)
# Headers whose whole value is a credential, whatever it contains.
HEADER = re.compile(
    r'(?i)\b((?:set-)?cookie|(?:proxy-)?authorization|x-[a-z-]*token|x-electerm-[a-z-]+)(\s*[=:]\s*)([^\r\n"\']+)'
)
BEARER = re.compile(r'(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}')
OTPAUTH = re.compile(r'(?i)otpauth://[^\s"\'<>]+')
URL_LOGIN = re.compile(r'(?i)\b([a-z][a-z0-9+.-]*://)[^\s/@:"\']*:[^\s/@"\']+@')
JWT = re.compile(r'\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]*)?')
HEX_SECRET = re.compile(r'\b[a-fA-F0-9]{48,}\b')
# Random base64 of 40 characters or more: needs mixed case and a digit, so
# that paths and long words are left alone.
BASE64 = re.compile(
    r'(?<![A-Za-z0-9+/_=.-])(?=[A-Za-z0-9+/_-]*[a-z])(?=[A-Za-z0-9+/_-]*[A-Z])(?=[A-Za-z0-9+/_-]*[0-9])'
    r'[A-Za-z0-9+_-]{40,}={0,2}(?![A-Za-z0-9+/_-])'
)
# Image and commit identifiers are public and useful in a log.
PUBLIC = re.compile(r'(?i)(sha256:|\bcommit[ :]+|object )$')


def _named(match):
    value = match.group(2)
    if value.startswith(MASK[:-1]) or value.strip('"\'') in ('', 'true', 'false', 'null', 'none'):
        return match.group(0)
    quote = value[0] if value[0] in '"\'' else ''
    return match.group(1) + quote + MASK + quote


def _named_line(match):
    return match.group(0) if match.group(2)[0] in '"\'' else match.group(1) + MASK


def _hex(match):
    before = match.string[max(0, match.start() - 16) : match.start()]
    return match.group(0) if PUBLIC.search(before) else MASK


def redact(text):
    text = OTPAUTH.sub(MASK, text)
    text = URL_LOGIN.sub(lambda m: m.group(1) + MASK + '@', text)
    text = HEADER.sub(lambda m: m.group(1) + m.group(2) + MASK, text)
    text = BEARER.sub(lambda m: m.group(1) + ' ' + MASK, text)
    text = ASSIGNED.sub(_named_line, text)
    text = NAMED.sub(_named, text)
    text = JWT.sub(MASK, text)
    text = HEX_SECRET.sub(_hex, text)
    return BASE64.sub(MASK, text)
