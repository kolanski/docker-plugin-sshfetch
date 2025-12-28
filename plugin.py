#!/usr/bin/env python3
"""
Docker Volume Plugin: sshfetch
Автоматически подтягивает файлы по SSH/Git при монтировании тома.

Использование в docker-compose.yml:

  # Вариант 1: SCP (один файл)
  volumes:
    code:
      driver: sshfetch
      driver_opts:
        source: user@host:/path/file.js

  # Вариант 2: Git archive (файл или папка из репо)
  volumes:
    code:
      driver: sshfetch
      driver_opts:
        type: git
        repo: git@github.com:user/repo.git
        branch: main
        path: src/app.js  # конкретный файл или папка

  # Вариант 3: Git clone (весь репо или shallow)
  volumes:
    code:
      driver: sshfetch
      driver_opts:
        type: git-clone
        repo: git@github.com:user/repo.git
        branch: main
        sparse: src/  # опционально: только эта папка
"""

import json
import os
import subprocess
import hashlib
import shutil
import tarfile
import tempfile
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import UnixStreamServer
import socket
import re

# Путь для хранения томов (propagatedMount в config.json)
VOLUMES_ROOT = Path("/mnt/volumes")
# Для Docker managed plugin сокет в /run/docker/plugins/ (монтируется Docker'ом)
# Для standalone — можно указать другой путь через ENV
import os as _os
SOCKET_PATH = _os.environ.get("PLUGIN_SOCKET", "/run/docker/plugins/sshfetch.sock")

# Хранилище метаданных томов
volumes_meta: dict = {}


def fetch_scp(source: str, target_path: Path) -> tuple[bool, str]:
    """Скачать файл через SCP"""
    try:
        result = subprocess.run(
            [
                "scp",
                "-o", "StrictHostKeyChecking=no",
                "-o", "BatchMode=yes",
                "-o", "ConnectTimeout=10",
                source,
                str(target_path)
            ],
            capture_output=True,
            text=True,
            timeout=60
        )
        if result.returncode != 0:
            return False, result.stderr.strip() or "SCP failed"
        return True, ""
    except subprocess.TimeoutExpired:
        return False, "SSH connection timeout"
    except Exception as e:
        return False, str(e)


def fetch_git_archive(repo: str, branch: str, path: str, target_dir: Path) -> tuple[bool, str]:
    """
    Скачать файл/папку через git archive (без клонирования).
    Работает через SSH, качает только нужный path.
    """
    try:
        # git archive --remote=repo --prefix=/ branch path | tar -x -C target
        with tempfile.NamedTemporaryFile(suffix='.tar', delete=False) as tmp:
            tmp_path = tmp.name

        # Формируем команду git archive
        cmd = [
            "git", "archive",
            f"--remote={repo}",
            "--format=tar",
            branch
        ]
        if path:
            cmd.append(path)

        print(f"[sshfetch] Running: {' '.join(cmd)}")
        
        result = subprocess.run(
            cmd,
            capture_output=True,
            timeout=120
        )
        
        if result.returncode != 0:
            error = result.stderr.decode().strip()
            # Некоторые серверы не поддерживают git archive --remote
            if "Operation not supported" in error or "fatal:" in error:
                return False, f"git archive failed (server may not support it): {error}"
            return False, error or "git archive failed"
        
        # Распаковываем tar
        target_dir.mkdir(parents=True, exist_ok=True)
        
        with tempfile.NamedTemporaryFile(suffix='.tar', delete=False) as tmp:
            tmp.write(result.stdout)
            tmp_path = tmp.name
        
        with tarfile.open(tmp_path, 'r') as tar:
            tar.extractall(path=target_dir)
        
        os.unlink(tmp_path)
        return True, ""
        
    except subprocess.TimeoutExpired:
        return False, "Git archive timeout"
    except Exception as e:
        return False, str(e)


def fetch_git_clone(repo: str, branch: str, sparse_path: str, target_dir: Path) -> tuple[bool, str]:
    """
    Клонировать репозиторий (shallow clone).
    Опционально: sparse checkout для конкретной папки.
    """
    try:
        # Удаляем старое если есть
        if target_dir.exists():
            shutil.rmtree(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)

        if sparse_path:
            # Sparse checkout — качаем только нужную папку
            commands = [
                ["git", "clone", "--filter=blob:none", "--no-checkout", "--depth=1", 
                 "--branch", branch, repo, str(target_dir)],
                ["git", "-C", str(target_dir), "sparse-checkout", "init", "--cone"],
                ["git", "-C", str(target_dir), "sparse-checkout", "set", sparse_path],
                ["git", "-C", str(target_dir), "checkout"],
            ]
        else:
            # Обычный shallow clone
            commands = [
                ["git", "clone", "--depth=1", "--branch", branch, repo, str(target_dir)]
            ]

        for cmd in commands:
            print(f"[sshfetch] Running: {' '.join(cmd)}")
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=300,
                env={**os.environ, "GIT_SSH_COMMAND": "ssh -o StrictHostKeyChecking=no"}
            )
            if result.returncode != 0:
                return False, result.stderr.strip() or "git clone failed"

        # Удаляем .git чтобы не занимал место
        git_dir = target_dir / ".git"
        if git_dir.exists():
            shutil.rmtree(git_dir)

        return True, ""

    except subprocess.TimeoutExpired:
        return False, "Git clone timeout"
    except Exception as e:
        return False, str(e)


def fetch_github_api(repo: str, branch: str, path: str, target_dir: Path) -> tuple[bool, str]:
    """
    Скачать через GitHub/GitLab API (HTTPS, без SSH).
    repo формат: github.com/user/repo или gitlab.com/user/repo
    """
    try:
        # Парсим URL
        match = re.match(r'(?:https?://)?(?:www\.)?(github|gitlab)\.com[/:]([^/]+)/([^/\.]+)', repo)
        if not match:
            return False, "Invalid repo format for API fetch. Use: github.com/user/repo"
        
        platform, owner, repo_name = match.groups()
        
        if platform == "github":
            # GitHub: скачиваем как zip
            url = f"https://api.github.com/repos/{owner}/{repo_name}/zipball/{branch}"
        else:
            # GitLab: скачиваем как tar.gz
            url = f"https://gitlab.com/{owner}/{repo_name}/-/archive/{branch}/{repo_name}-{branch}.tar.gz"
        
        print(f"[sshfetch] Downloading from: {url}")
        
        with tempfile.NamedTemporaryFile(suffix='.archive', delete=False) as tmp:
            tmp_path = tmp.name
        
        result = subprocess.run(
            ["curl", "-L", "-o", tmp_path, "-f", url],
            capture_output=True,
            text=True,
            timeout=300
        )
        
        if result.returncode != 0:
            return False, f"Download failed: {result.stderr}"
        
        # Распаковываем
        target_dir.mkdir(parents=True, exist_ok=True)
        
        if platform == "github":
            # zip файл
            subprocess.run(["unzip", "-o", "-q", tmp_path, "-d", str(target_dir)], check=True)
            # GitHub создаёт папку user-repo-hash/, перемещаем содержимое
            for item in target_dir.iterdir():
                if item.is_dir() and item.name.startswith(f"{owner}-{repo_name}"):
                    for child in item.iterdir():
                        shutil.move(str(child), str(target_dir / child.name))
                    item.rmdir()
                    break
        else:
            # tar.gz файл
            subprocess.run(["tar", "-xzf", tmp_path, "-C", str(target_dir), "--strip-components=1"], check=True)
        
        os.unlink(tmp_path)
        
        # Если указан path, оставляем только его
        if path:
            wanted = target_dir / path
            if wanted.exists():
                with tempfile.TemporaryDirectory() as tmpdir:
                    tmp_wanted = Path(tmpdir) / "wanted"
                    shutil.move(str(wanted), str(tmp_wanted))
                    shutil.rmtree(target_dir)
                    target_dir.mkdir(parents=True)
                    shutil.move(str(tmp_wanted), str(target_dir / Path(path).name))
        
        return True, ""
        
    except Exception as e:
        return False, str(e)


class VolumeHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        print(f"[sshfetch] {args[0]}")

    def respond(self, data: dict):
        response = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", len(response))
        self.end_headers()
        self.wfile.write(response)

    def read_body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0))
        if length:
            return json.loads(self.rfile.read(length))
        return {}

    def do_GET(self):
        self.handle_request()

    def do_POST(self):
        self.handle_request()

    def handle_request(self):
        path = self.path

        if path == "/Plugin.Activate":
            self.respond({"Implements": ["VolumeDriver"]})

        elif path == "/VolumeDriver.Create":
            req = self.read_body()
            name = req.get("Name", "")
            opts = req.get("Opts", {})
            
            # Определяем тип источника
            fetch_type = opts.get("type", "scp")  # scp | git | git-clone | github
            
            volumes_meta[name] = {
                "type": fetch_type,
                # Для SCP
                "source": opts.get("source", ""),
                "target_name": opts.get("target_name", ""),
                # Для Git
                "repo": opts.get("repo", ""),
                "branch": opts.get("branch", "main"),
                "path": opts.get("path", ""),  # файл/папка в репо
                "sparse": opts.get("sparse", ""),  # для git-clone sparse checkout
                # Общие
                "refresh": opts.get("refresh", "false").lower() == "true"
            }
            
            print(f"[sshfetch] Created volume '{name}' type={fetch_type}")
            self.respond({})

        elif path == "/VolumeDriver.Mount":
            req = self.read_body()
            name = req.get("Name", "")
            
            mountpoint = VOLUMES_ROOT / name
            mountpoint.mkdir(parents=True, exist_ok=True)
            
            meta = volumes_meta.get(name, {})
            fetch_type = meta.get("type", "scp")
            should_refresh = meta.get("refresh", False)
            
            # Проверяем нужно ли качать
            marker = mountpoint / ".fetched"
            should_fetch = should_refresh or not marker.exists()
            
            if not should_fetch:
                print(f"[sshfetch] Using cached volume '{name}'")
                self.respond({"Mountpoint": str(mountpoint)})
                return
            
            success = False
            error = ""
            
            if fetch_type == "scp":
                # === SCP: один файл ===
                source = meta.get("source", "")
                if source:
                    target_name = meta.get("target_name") or Path(source.split(":")[-1]).name
                    target_path = mountpoint / target_name
                    print(f"[sshfetch] SCP: {source} -> {target_path}")
                    success, error = fetch_scp(source, target_path)
                else:
                    error = "No source specified"
                    
            elif fetch_type == "git":
                # === Git Archive: файл/папка без клонирования ===
                repo = meta.get("repo", "")
                branch = meta.get("branch", "main")
                git_path = meta.get("path", "")
                
                if repo:
                    print(f"[sshfetch] Git archive: {repo}:{branch}/{git_path}")
                    success, error = fetch_git_archive(repo, branch, git_path, mountpoint)
                else:
                    error = "No repo specified"
                    
            elif fetch_type == "git-clone":
                # === Git Clone: полный/sparse клон ===
                repo = meta.get("repo", "")
                branch = meta.get("branch", "main")
                sparse = meta.get("sparse", "")
                
                if repo:
                    print(f"[sshfetch] Git clone: {repo}:{branch} sparse={sparse or 'full'}")
                    success, error = fetch_git_clone(repo, branch, sparse, mountpoint)
                else:
                    error = "No repo specified"
                    
            elif fetch_type == "github" or fetch_type == "gitlab":
                # === GitHub/GitLab API: через HTTPS ===
                repo = meta.get("repo", "")
                branch = meta.get("branch", "main")
                git_path = meta.get("path", "")
                
                if repo:
                    print(f"[sshfetch] API fetch: {repo}:{branch}/{git_path}")
                    success, error = fetch_github_api(repo, branch, git_path, mountpoint)
                else:
                    error = "No repo specified"
            else:
                error = f"Unknown type: {fetch_type}"
            
            if success:
                # Создаём маркер что скачали
                marker.touch()
                print(f"[sshfetch] Successfully fetched volume '{name}'")
                self.respond({"Mountpoint": str(mountpoint)})
            else:
                print(f"[sshfetch] Error: {error}")
                self.respond({"Err": error})

        elif path == "/VolumeDriver.Unmount":
            self.respond({})

        elif path == "/VolumeDriver.Remove":
            req = self.read_body()
            name = req.get("Name", "")
            
            # Удаляем директорию тома
            mountpoint = VOLUMES_ROOT / name
            if mountpoint.exists():
                shutil.rmtree(mountpoint)
            
            # Удаляем метаданные
            volumes_meta.pop(name, None)
            
            print(f"[sshfetch] Removed volume '{name}'")
            self.respond({})

        elif path == "/VolumeDriver.Path":
            req = self.read_body()
            name = req.get("Name", "")
            mountpoint = VOLUMES_ROOT / name
            self.respond({"Mountpoint": str(mountpoint)})

        elif path == "/VolumeDriver.Get":
            req = self.read_body()
            name = req.get("Name", "")
            mountpoint = VOLUMES_ROOT / name
            
            if name in volumes_meta:
                self.respond({
                    "Volume": {
                        "Name": name,
                        "Mountpoint": str(mountpoint),
                        "Status": {}
                    }
                })
            else:
                self.respond({"Err": f"Volume {name} not found"})

        elif path == "/VolumeDriver.List":
            vols = [
                {
                    "Name": name,
                    "Mountpoint": str(VOLUMES_ROOT / name)
                }
                for name in volumes_meta
            ]
            self.respond({"Volumes": vols})

        elif path == "/VolumeDriver.Capabilities":
            self.respond({"Capabilities": {"Scope": "local"}})

        else:
            self.respond({"Err": f"Unknown endpoint: {path}"})


class UnixHTTPServer(UnixStreamServer):
    def server_bind(self):
        # Удаляем старый сокет если есть
        if os.path.exists(self.server_address):
            os.unlink(self.server_address)
        UnixStreamServer.server_bind(self)
        os.chmod(self.server_address, 0o660)


def main():
    # Создаём директории
    VOLUMES_ROOT.mkdir(parents=True, exist_ok=True)
    Path("/run/docker/plugins").mkdir(parents=True, exist_ok=True)
    
    print(f"[sshfetch] Starting Docker Volume Plugin")
    print(f"[sshfetch] Socket: {SOCKET_PATH}")
    print(f"[sshfetch] Volumes root: {VOLUMES_ROOT}")
    
    server = UnixHTTPServer(SOCKET_PATH, VolumeHandler)
    
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[sshfetch] Shutting down...")
    finally:
        if os.path.exists(SOCKET_PATH):
            os.unlink(SOCKET_PATH)


if __name__ == "__main__":
    main()
