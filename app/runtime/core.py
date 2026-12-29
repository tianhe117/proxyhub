"""Verified releases and recoverable replacement of the shared executable."""

import asyncio
import gzip
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

import httpx

from ..models import Problem
from .mihomo import version

REPO = "MetaCubeX/mihomo"
TAG = r"v[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}"
FILES = ("mihomo", "mihomo.previous", "previous.sha256")
ACTIONS = {"install": "安装", "upgrade": "升级", "downgrade": "降级"}


def release_info(meta, requested):
    tag = meta["tag_name"]
    if not re.fullmatch(TAG, tag) or requested and tag != requested:
        raise ValueError
    name = f"mihomo-linux-amd64-compatible-{tag}.gz"
    asset = next(a for a in meta["assets"] if a["name"] == name)
    digest = asset["digest"]
    if not re.fullmatch("sha256:[a-f0-9]{64}", digest):
        raise ValueError
    return tag, f"https://github.com/{REPO}/releases/download/{tag}/{name}", digest[7:]


async def release(requested):
    path = "tags/" + requested if requested else "latest"
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=30) as client:
            response = await client.get(f"https://api.github.com/repos/{REPO}/releases/{path}")
            response.raise_for_status()
            return release_info(response.json(), requested)
    except (httpx.HTTPError, KeyError, ValueError, TypeError, StopIteration):
        raise Problem("无法获取 Mihomo 发布版本或校验信息，请检查网络和版本", 503) from None


async def resolve(h, action, body):
    requested = body.get("target_version")
    if body and (
        set(body) != {"target_version"}
        or not isinstance(requested, str)
        or not re.fullmatch(TAG, requested)
    ):
        raise Problem("请指定 v主版本.次版本.修订号")
    current = h.core["version"]
    if action == "downgrade":
        prev = h.core["previous_version"]
        if not current or not prev or requested and requested != prev:
            raise Problem("无对应的可降级版本")
        return prev, None, h.rt.previous_digest
    if (action == "install") == bool(current):
        raise Problem("内核安装状态已变化，请刷新")
    info = await release(requested)
    if current:

        def number(v):
            return tuple(map(int, v[1:].split(".")))

        if not re.fullmatch(TAG, current) or number(info[0]) <= number(current):
            raise Problem("没有可用的更新版本")
    return info


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


async def download(url, archive):
    try:
        async with asyncio.timeout(1800), httpx.AsyncClient(trust_env=False, timeout=45) as client:
            for _ in range(5):
                async with client.stream("GET", url) as response:
                    if (
                        response.has_redirect_location
                        and response.next_request.url.scheme == "https"
                    ):
                        url = response.next_request.url
                        continue
                    response.raise_for_status()
                    with archive.open("xb") as out:
                        async for chunk in response.aiter_bytes(65536):
                            out.write(chunk)
                            if out.tell() > 64 << 20:
                                raise Problem("内核压缩包过大")
                    return
            raise Problem("下载重定向次数过多")
    except (httpx.HTTPError, TimeoutError):
        raise Problem("Mihomo 下载失败，请检查网络", 503) from None


def unpack(src, dest, expected, compressed):
    if digest(src) != expected:
        raise Problem("内核 SHA-256 校验失败")
    with (gzip.open if compressed else open)(src, "rb") as f, dest.open("xb") as out:
        header = f.read(20)
        if header[:6] != b"\x7fELF\x02\x01" or header[18:] != b"\x3e\x00":
            raise Problem("内核平台不匹配，需要 Linux amd64")
        out.write(header)
        while chunk := f.read(262144):
            out.write(chunk)
            if out.tell() > 192 << 20:
                raise Problem("内核解压内容过大")
        out.flush()
        os.fsync(out.fileno())
    dest.chmod(0o700)


def sync_dir(folder):
    fd = os.open(folder, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def recover(folder):
    # Only a fully prepared journal is renamed to .rollback. Keep the originals
    # until every restore has completed so a second interruption is harmless.
    journal = folder / ".rollback"
    if not journal.exists():
        return False
    saved = json.loads((journal / "manifest").read_text())
    if set(saved) != set(FILES):
        raise RuntimeError("内核恢复记录不完整")
    for name, checksum in saved.items():
        if checksum is not None and digest(journal / name) != checksum:
            raise RuntimeError("内核恢复文件损坏")
    for name, checksum in saved.items():
        if checksum is None:
            (folder / name).unlink(missing_ok=True)
        else:
            tmp = journal / "restore"
            tmp.unlink(missing_ok=True)
            os.link(journal / name, tmp)
            tmp.replace(folder / name)
    finish(folder)
    return True


def finish(folder):
    sync_dir(folder)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        (folder / ".rollback").rename(Path(tmp) / "done")
        sync_dir(folder)


def replace(folder, candidate, upgrade):
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        backup = Path(tmp) / "backup"
        backup.mkdir()
        saved = {}
        for name in FILES:
            path = folder / name
            if path.exists():
                os.link(path, backup / name)
                saved[name] = digest(path)
            else:
                saved[name] = None
        with (backup / "manifest").open("w") as f:
            json.dump(saved, f)
            f.flush()
            os.fsync(f.fileno())
        sync_dir(backup)
        backup.rename(folder / ".rollback")
        sync_dir(folder)
        previous, record = (folder / n for n in FILES[1:])
        if upgrade:
            (folder / "mihomo").replace(previous)
            checksum = Path(tmp) / "digest"
            with checksum.open("w") as f:
                f.write(saved["mihomo"])
                f.flush()
                os.fsync(f.fileno())
            checksum.replace(record)
        else:
            previous.unlink(missing_ok=True)
            record.unlink(missing_ok=True)
        candidate.replace(folder / "mihomo")


async def identify(rt):
    binary = rt.binary
    previous = binary.with_name(FILES[1])
    record = binary.with_name(FILES[2])
    rt.previous_digest = None
    current = await version(binary)
    prev = None
    if current and previous.is_file() and record.is_file():
        checksum = await asyncio.to_thread(digest, previous)
        if record.read_bytes() == checksum.encode():
            prev = await version(previous)
            rt.previous_digest = checksum
    rt.h.core.update(installed=bool(current), version=current, previous_version=prev)


async def change(h, action, info, data, validate):
    rt = h.rt
    folder = rt.binary.parent
    tag, url, checksum = info
    label = ACTIONS[action] + " Mihomo " + tag
    try:
        with tempfile.TemporaryDirectory(dir=folder, prefix=".release-") as tmp:
            candidate = Path(tmp) / "candidate"
            src = folder / FILES[1]
            if url:
                data["stage"] = "下载"
                src = Path(tmp) / "archive"
                await download(url, src)
            data["stage"] = "检查"
            await asyncio.to_thread(unpack, src, candidate, checksum, bool(url))
            if await version(candidate) != tag:
                raise Problem("内核版本或执行权限异常")
            async with h.lock:
                validate()
                if await version(rt.binary) != h.core["version"]:
                    raise Problem("当前内核文件已变化，请重启应用")
                await rt.preflight_all(candidate)
                validate()

                async def swap():
                    try:
                        await asyncio.to_thread(replace, folder, candidate, action == "upgrade")
                        await identify(rt)
                        if h.core["version"] != tag:
                            raise Problem("替换后版本不符")
                        await asyncio.to_thread(finish, folder)
                    except Exception:
                        await asyncio.to_thread(recover, folder)
                        await identify(rt)
                        raise Problem("替换失败，已还原原文件") from None

                result = await rt.restart(data, swap)
    except Exception as exc:
        reason = str(exc) if isinstance(exc, Problem) else "请检查发布包、磁盘和权限"
        result = dict(
            status="failed", message=data["stage"] + "失败，" + reason, core=h.core.copy()
        )
    message = label + " · " + result.get("message", "已完成")
    h.events.write("core", message, result["status"] != "success")
    return result
