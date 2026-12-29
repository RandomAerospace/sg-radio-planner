# Release security review for 1.1.0

Astra reviewed the source, staged runtime and earlier archives on 29 December 2026. This was a defensive review. It did not include penetration testing, a clean-machine installation or a publisher identity check.

## Checks before distribution

- Keep the installer, source tables and map archive local pending the permissions described in the [data sources](data-sources.md). The same unresolved rights apply when the map is packaged inside the installer.
- The candidate is unsigned. Its SHA-256 manifest detects mismatched files when obtained from a trusted source. It cannot authenticate the publisher. Sign the final installer before generating its final hash and sign the manifest separately when signing credentials are available.
- Packaging pins the managed Python version, verifies application dependency hashes and writes the installed package inventory to `runtime-requirements.txt`. These checks rely on a trusted build machine, managed interpreter and build tools.
- The packaging checks compare region bounds, tree indices, photo flags, building totals and tile counts with the source data. Only listed map files and matching tiles enter the archives. The documentation check rejects local project paths.

## Local service and data

The server listens on IPv4 loopback. It checks the requested host and browser origin, limits JSON body sizes and identifies its API to the desktop launcher. This identification helps detect an unrelated server on the port. It does not authenticate local processes. Other processes on the same machine can access the latest GNU Radio channel.

Use `?offline=1` to avoid automatic external map and feed requests. Normal mode validates live data before replacing cached files. The server can reuse a previously validated cache when refresh fails. See the [readme](https://github.com/RandomAerospace/sg-radio-planner/blob/main/README.md) for local data removal.

Treat training workspaces and Python pickle files as trusted code. The desktop planner uses the generated map directly.
