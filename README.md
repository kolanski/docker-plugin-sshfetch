# sshfetch - Docker Volume Plugin

Docker volume plugin that automatically fetches files from SSH, Git, or GitHub when containers start.

## Features

- **SCP** - fetch single files via SSH
- **Git Archive** - fetch file/folder from repo without cloning
- **Git Clone** - shallow clone with optional sparse checkout
- **GitHub/GitLab API** - fetch from public repos via HTTPS (no SSH needed)

Files are fetched **before** container starts, so your app sees them immediately.

## Installation

### From GitHub Container Registry (recommended)

```bash
docker plugin install ghcr.io/YOUR_USERNAME/sshfetch-plugin:latest
```

### Build locally

```bash
git clone https://github.com/YOUR_USERNAME/sshfetch-plugin.git
cd sshfetch-plugin
make install
```

### Verify installation

```bash
docker plugin ls
# Should show: sshfetch:latest   enabled
```

## Usage

### GitHub/GitLab (no SSH required)

```yaml
services:
  app:
    image: node:20-alpine
    command: node /code/index.js
    volumes:
      - code:/code

volumes:
  code:
    driver: sshfetch:latest
    driver_opts:
      type: github
      repo: github.com/expressjs/express
      branch: master
```

### Git Clone (SSH)

```yaml
volumes:
  code:
    driver: sshfetch:latest
    driver_opts:
      type: git-clone
      repo: git@github.com:user/myapp.git
      branch: main
      sparse: src/  # optional: only this folder
```

### Git Archive (SSH, faster)

```yaml
volumes:
  code:
    driver: sshfetch:latest
    driver_opts:
      type: git
      repo: git@github.com:user/myapp.git
      branch: main
      path: src/app.js  # specific file or folder
```

### SCP (single file)

```yaml
volumes:
  code:
    driver: sshfetch:latest
    driver_opts:
      source: deploy@server:/home/deploy/app/index.js
      # type: scp  (default)
```

## Options Reference

| Option | Type | Description |
|--------|------|-------------|
| `type` | all | `scp` (default), `git`, `git-clone`, `github`, `gitlab` |
| `source` | scp | SSH path: `user@host:/path/file` |
| `repo` | git* | Repository URL |
| `branch` | git* | Branch name (default: `main`) |
| `path` | git, github | Specific file/folder in repo |
| `sparse` | git-clone | Sparse checkout path |
| `refresh` | all | `"true"` to re-fetch on every mount |
| `target_name` | scp | Rename downloaded file |

## SSH Keys

For SSH-based methods (`scp`, `git`, `git-clone`), ensure SSH keys are accessible:

```bash
# Plugin runs inside Docker, so you may need to configure SSH agent forwarding
# or use deploy keys for the repository
```

For public repos, use `github` or `gitlab` type - no SSH needed.

## Development

```bash
# Build and install
make install

# Run tests
make test

# Clean up
make clean

# Push to registry
make push
```

## How It Works

```
docker-compose up
       │
       ▼
Docker calls VolumeDriver.Mount
       │
       ▼
Plugin fetches files (scp/git/curl)
       │
       ▼
Docker starts container with mounted volume
       │
       ▼
Container sees files immediately
```

## Uninstall

```bash
docker plugin disable sshfetch:latest
docker plugin rm sshfetch:latest
```

## License

MIT
