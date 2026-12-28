# Roadmap

[中文](roadmap.zh-CN.md)

What is committed for coming releases, and what is only suggested. An item leaves this page when
it ships, and its release notes say so; it is not dropped or reduced without the owner's decision.

## Committed

Nothing at present. Everything that was committed here has shipped: rate limiting and resource
protection in v0.12.0, and the later releases as their notes describe.

## Suggested, not committed

Open since v0.11.0; neither is implemented:

- Optional, explicit retirement of an old host agent during a guided move (today the installer
  refuses and names it).
- An installer option to download the bundled Java runtime ahead of a move out of a BaoTa tree.

## Needs Electerm Web itself

This extension cannot solve these without a change of the host:

- The host's own login backoff counts by the address of the connection, so behind a proxy it is
  shared by everybody ([details](install.md#known-limitation-the-hosts-login-backoff-behind-a-proxy)).
- The host does not end when it is asked to stop. While the extension is loaded it ends the host,
  for which it has to read the host's internal list of components; alone, the host still needs
  systemd's full stop timeout.

## Not verified yet

- The Chinese BaoTa edition itself and a physical ARM64 device
  ([what was tested](compatibility.md#deployments-and-the-reverse-proxy)).
- Every release tests the commercial CAPTCHAs with simulated vendors. Whether a vendor accepts your
  site needs your keys and a person: use the console's test on your own domain.
