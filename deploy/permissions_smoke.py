"""Build from tar contexts with umask-077 modes, even on a Windows Docker host."""

import io
import json
import subprocess
import tarfile
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]


def restrictive_context(component):
    tracked = subprocess.check_output(
        ["git", "-C", str(ROOT), "ls-files", "-z", "--", component],
    ).decode().split("\0")
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        directories = set()
        for name in filter(None, tracked):
            path = (ROOT / name).relative_to(ROOT / component)
            for parent in reversed(path.parents):
                if parent != Path(".") and parent not in directories:
                    entry = tarfile.TarInfo(parent.as_posix())
                    entry.type = tarfile.DIRTYPE
                    entry.mode = 0o700
                    archive.addfile(entry)
                    directories.add(parent)
            data = (ROOT / name).read_bytes()
            entry = tarfile.TarInfo(path.as_posix())
            entry.mode = 0o600
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    return buffer.getvalue()


def docker(*args, **options):
    return subprocess.run(["docker", *args], check=True, **options)


def main():
    name = "which-way-permissions-" + uuid4().hex[:10]
    images = {role: f"{name}-{role}:test" for role in ("backend", "frontend")}
    started = False
    try:
        for role, image in images.items():
            docker("build", "--tag", image, "-", input=restrictive_context(role))
        docker("run", "--detach", "--rm", "--name", name, "--read-only",
               "--tmpfs", "/tmp", "--tmpfs", "/var/lib/which-way/private:uid=10001,gid=10001",
               "--tmpfs", "/var/lib/which-way/artifacts:uid=10001,gid=10001", images["backend"])
        started = True
        proof = """
import json
import os
from pathlib import Path
from urllib.request import urlopen

assert os.getuid() == os.getgid() == 10001
for path in (Path('/app/app'), *Path('/app/app').rglob('*')):
    assert path.stat().st_uid == 0 and not path.stat().st_mode & 0o022, path
    assert os.access(path, os.R_OK | (os.X_OK if path.is_dir() else 0)), path
    assert not os.access(path, os.W_OK), path
with urlopen('http://127.0.0.1:8000/api/health', timeout=2) as response:
    assert json.load(response) == {'status': 'ok'}
"""
        deadline = monotonic() + 45
        while True:
            check = subprocess.run(["docker", "exec", name, "python", "-c", proof], capture_output=True)
            if check.returncode == 0:
                break
            if monotonic() >= deadline:
                raise RuntimeError(check.stderr.decode())
            sleep(1)
        docker("run", "--rm", "--user", "nginx", "--entrypoint", "sh", images["frontend"], "-ec",
               "test -r /etc/nginx/conf.d/default.conf; test -r /usr/share/nginx/html/index.html; "
               "test -x /usr/share/nginx/html/assets; test ! -w /usr/share/nginx/html/index.html")
        print(json.dumps({"backend_uid_gid": "10001:10001", "health": "ok", "root_owned_code": True,
                          "frontend_nginx_readable_assets": True, "restrictive_copy_modes": "0700/0600"}))
    finally:
        if started:
            docker("stop", name)
        for image in images.values():
            subprocess.run(["docker", "image", "rm", image], capture_output=True)


if __name__ == "__main__":
    main()
