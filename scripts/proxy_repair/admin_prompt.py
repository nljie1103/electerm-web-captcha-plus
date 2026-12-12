"""Questions and grant text for the administrator on the controlling terminal."""


def open_terminal():
    """Return (reader, writer) for the controlling terminal, or None without one.

    The caller closes both, normally with `with reader, writer:`.
    """
    try:
        reader = open('/dev/tty', encoding='utf8')  # noqa: SIM115 - closed by the caller
    except OSError:
        return None
    try:
        writer = open('/dev/tty', 'w', encoding='utf8')  # noqa: SIM115 - closed by the caller
    except OSError:
        reader.close()
        return None
    return reader, writer


def ask(reader, writer, text):
    writer.write(text)
    writer.flush()
    return reader.readline().strip().lower() in ('y', 'yes')


def grant_lines(web):
    if web:
        return (
            '  授权 / Grants:   root 修复器仅可对此站点执行 check/status/apply/rollback/commit 固定操作\n'
            '                   a root-owned helper limited to check/status/apply/rollback/commit on this site\n'
        )
    return (
        '  安装 / Installs: 仅供此站点使用的 root 修复器，只能以你本人的 sudo 运行（不授予免密规则）\n'
        '                   a root-owned helper for this site, run only with your own sudo (no passwordless rule)\n'
    )
