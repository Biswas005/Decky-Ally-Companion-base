"""User-space installer for the graphics tools, run as the Decky user (never as root).

    python3 -I toolinst.py install|remove|status <tool> [home]

Everything goes below the user's home, like ProtonUp-Qt or the lsfg-vk manual install, so it works
the same on SteamOS and on Bazzite (both have a read-only /usr) and nothing of the system changes:

- lsfg-vk (frame generation, AFMF alternative): the upstream build, pinned by SHA-256, into
  ~/.local/{lib,share/vulkan/implicit_layer.d,bin}. Needs Lossless Scaling from Steam (its
  lsfg-vk beta branch) for the frame generation model.
- vkBasalt (sharpening, Radeon Image Sharpening alternative): Ubuntu 24.04's package, pinned by
  SHA-256, library into ~/.local/lib/vkbasalt and its layer manifest pointing there. Skipped where
  the system already ships vkBasalt (Bazzite).
- GE-Proton (needed for the FSR 4 upgrade): the latest release from GloriousEggroll's GitHub,
  checked against its .sha512sum, into Steam's compatibilitytools.d.

Every download is checked before anything is unpacked; archives are unpacked member by member to
fixed destinations (no paths from the archive are trusted). Prints one JSON object.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

UA = "ally-companion/decky (+https://github.com/Biswas005/Decky-Ally-Companion-base)"

LSFG = {
    "url": "https://builds.lsfg-vk.dev/lsfg-vk-2.0.0.tar.xz",
    "sha256": "08bdbdf373a111022df87dac7aa87e3b564bb841f961552e3ca85fea12b5aa74",
    "version": "2.0.0",
    "files": {  # archive member -> path below ~/.local, mode
        "lib/liblsfg-vk-layer.so": ("lib/liblsfg-vk-layer.so", 0o644),
        "lib/liblsfg-vk-layer.x86.so": ("lib/liblsfg-vk-layer.x86.so", 0o644),
        "share/vulkan/implicit_layer.d/VkLayer_LSFGVK_frame_generation.json":
            ("share/vulkan/implicit_layer.d/VkLayer_LSFGVK_frame_generation.json", 0o644),
        "share/vulkan/implicit_layer.d/VkLayer_LSFGVK_frame_generation.x86.json":
            ("share/vulkan/implicit_layer.d/VkLayer_LSFGVK_frame_generation.x86.json", 0o644),
        "bin/lsfg-vk-cli": ("bin/lsfg-vk-cli", 0o755),
    },
    "required": ("lib/liblsfg-vk-layer.so", "share/vulkan/implicit_layer.d/VkLayer_LSFGVK_frame_generation.json"),
}
LOSSLESS_APP = "993090"
LOSSLESS_BRANCH = "lsfg-vk"

VKBASALT = {
    "url": "https://archive.ubuntu.com/ubuntu/pool/universe/v/vkbasalt/vkbasalt_0.3.2.10-1_amd64.deb",
    "sha256": "ca60311a6d3a1edf6d86cda4f7f5f700265cff58ac3f610100baf96a0b7493ea",
    "version": "0.3.2.10",
    "lib_member": "./usr/lib/x86_64-linux-gnu/vkbasalt/libvkbasalt.so",
    "json_member": "./usr/share/vulkan/implicit_layer.d/vkBasalt.json",
}
VKBASALT_LIB = "lib/vkbasalt/libvkbasalt.so"  # below ~/.local
VKBASALT_JSON = "share/vulkan/implicit_layer.d/vkBasalt.ally-companion.json"
SYSTEM_LAYER_DIRS = ("/usr/share/vulkan/implicit_layer.d", "/etc/vulkan/implicit_layer.d")

GE_REPO = "GloriousEggroll/proton-ge-custom"
GE_TAG = re.compile(r"^GE-Proton\d+-\d+$")
MAX_DOWNLOAD = 2 * 1024 ** 3


# ------------------------------------------------------------------ helpers
def local(home: str, rel: str) -> str:
    return os.path.join(home, ".local", rel)


def download(url: str, dest: str, max_bytes: int = MAX_DOWNLOAD, timeout: int = 1800) -> None:
    r = subprocess.run(["curl", "-fsSL", "--max-time", str(timeout), "--max-filesize", str(max_bytes), "-A", UA,
                        "-o", dest, url], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"download failed: {url.rsplit('/', 1)[-1]} ({r.stderr.strip()[:120]})")


def file_hash(path: str, algo: str) -> str:
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_hash(path: str, algo: str, expected: str) -> None:
    got = file_hash(path, algo)
    if got.lower() != expected.lower():
        raise RuntimeError(f"checksum mismatch for {os.path.basename(path)}: refusing to install")


def write_atomic(dest: str, data: bytes, mode: int) -> None:
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.islink(dest):
        os.unlink(dest)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(dest), prefix=f".{os.path.basename(dest)}.")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, dest)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def remove_files(paths) -> list:
    done = []
    for p in paths:
        if os.path.lexists(p) and not os.path.isdir(p):
            os.unlink(p)
            done.append(p)
    return done


def steam_root(home: str) -> str:
    for cand in (os.path.join(home, ".steam", "root"), os.path.join(home, ".local", "share", "Steam"),
                 os.path.join(home, ".steam", "steam")):
        if os.path.isdir(os.path.join(cand, "steamapps")) or os.path.isdir(os.path.join(cand, "config")):
            return os.path.realpath(cand)
    return os.path.join(home, ".local", "share", "Steam")


def library_roots(home: str) -> list:
    root = steam_root(home)
    roots = [root]
    for vdf in (os.path.join(root, "steamapps", "libraryfolders.vdf"), os.path.join(root, "config", "libraryfolders.vdf")):
        try:
            text = open(vdf, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        for m in re.finditer(r'"path"\s+"([^"]+)"', text):
            p = m.group(1).replace("\\\\", "\\")
            if os.path.isdir(p) and os.path.realpath(p) not in [os.path.realpath(r) for r in roots]:
                roots.append(p)
    return roots


# ------------------------------------------------------------------ lsfg-vk
def lossless_status(home: str) -> dict:
    for root in library_roots(home):
        manifest = os.path.join(root, "steamapps", f"appmanifest_{LOSSLESS_APP}.acf")
        if not os.path.isfile(manifest):
            continue
        text = open(manifest, encoding="utf-8", errors="replace").read()
        m = re.search(r'"BetaKey"\s+"([^"]*)"', text)
        branch = m.group(1) if m else ""
        dll = os.path.join(root, "steamapps", "common", "Lossless Scaling", "lsfg-vk.dll")
        return {"installed": True, "branch": branch or "public", "branchOk": branch == LOSSLESS_BRANCH,
                "dll": dll if os.path.isfile(dll) else None}
    return {"installed": False, "branch": None, "branchOk": False, "dll": None}


def lsfg_status(home: str) -> dict:
    ok = all(os.path.isfile(local(home, LSFG["files"][m][0])) for m in LSFG["required"])
    return {"installed": ok, "version": LSFG["version"] if ok else None, "lossless": lossless_status(home)}


def lsfg_install(home: str) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        arc = os.path.join(tmp, "lsfg.tar.xz")
        download(LSFG["url"], arc, 200 * 1024 ** 2)
        check_hash(arc, "sha256", LSFG["sha256"])
        found = set()
        with tarfile.open(arc, "r:xz") as t:
            for member in t.getmembers():
                name = member.name[2:] if member.name.startswith("./") else member.name
                if name in LSFG["files"] and member.isfile():
                    rel, mode = LSFG["files"][name]
                    data = t.extractfile(member).read()
                    write_atomic(local(home, rel), data, mode)
                    found.add(name)
    missing = [m for m in LSFG["required"] if m not in found]
    if missing:
        raise RuntimeError("the lsfg-vk archive lacks " + ", ".join(missing))
    return lsfg_status(home)


def lsfg_remove(home: str) -> dict:
    remove_files(local(home, rel) for rel, _ in LSFG["files"].values())
    return lsfg_status(home)


# ------------------------------------------------------------------ vkBasalt
def vkbasalt_system() -> bool:
    for d in SYSTEM_LAYER_DIRS:
        try:
            if any(n.lower().startswith("vkbasalt") and n.endswith(".json") for n in os.listdir(d)):
                return True
        except OSError:
            continue
    return False


def vkbasalt_status(home: str) -> dict:
    mine = os.path.isfile(local(home, VKBASALT_LIB)) and os.path.isfile(local(home, VKBASALT_JSON))
    system = vkbasalt_system()
    return {"installed": mine or system, "system": system, "ours": mine, "version": VKBASALT["version"] if mine else None}


def deb_member(deb: str, prefix: str) -> bytes:
    """The data.tar.* member of a .deb (an ar archive)."""
    with open(deb, "rb") as f:
        if f.read(8) != b"!<arch>\n":
            raise RuntimeError("not a Debian package")
        while True:
            header = f.read(60)
            if len(header) < 60:
                break
            name = header[:16].decode().strip().rstrip("/")
            size = int(header[48:58].decode().strip())
            data = f.read(size)
            if size % 2:
                f.read(1)
            if name.startswith(prefix):
                return name.encode() + b"\0" + data
    raise RuntimeError(f"{prefix} not found in package")


def decompress(name: str, data: bytes) -> bytes:
    if name.endswith(".zst"):
        try:
            from compression import zstd  # Python 3.14 (SteamOS 3.9)
            return zstd.decompress(data)
        except ImportError:
            pass
        try:
            r = subprocess.run(["zstd", "-dc"], input=data, capture_output=True)
        except FileNotFoundError:
            raise RuntimeError("zstd is needed to unpack vkBasalt and is missing") from None
        if r.returncode != 0:
            raise RuntimeError("zstd failed to unpack vkBasalt")
        return r.stdout
    if name.endswith(".xz"):
        import lzma
        return lzma.decompress(data)
    if name.endswith(".gz"):
        import gzip
        return gzip.decompress(data)
    raise RuntimeError(f"unknown compression of {name}")


def vkbasalt_install(home: str) -> dict:
    if vkbasalt_system():
        return vkbasalt_status(home)  # the system's own copy serves
    with tempfile.TemporaryDirectory() as tmp:
        deb = os.path.join(tmp, "vkbasalt.deb")
        download(VKBASALT["url"], deb, 20 * 1024 ** 2)
        check_hash(deb, "sha256", VKBASALT["sha256"])
        raw = deb_member(deb, "data.tar")
        name, _, payload = raw.partition(b"\0")
        tar_bytes = decompress(name.decode(), payload)
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as t:
        lib = t.extractfile(VKBASALT["lib_member"]).read()
        manifest = json.loads(t.extractfile(VKBASALT["json_member"]).read())
    lib_path = local(home, VKBASALT_LIB)
    manifest["layer"]["library_path"] = lib_path
    write_atomic(lib_path, lib, 0o644)
    write_atomic(local(home, VKBASALT_JSON), (json.dumps(manifest, indent=2) + "\n").encode(), 0o644)
    return vkbasalt_status(home)


def vkbasalt_remove(home: str) -> dict:
    remove_files([local(home, VKBASALT_LIB), local(home, VKBASALT_JSON)])
    try:
        os.rmdir(os.path.dirname(local(home, VKBASALT_LIB)))
    except OSError:
        pass
    return vkbasalt_status(home)


# Colour modes (GameVisual alternative): a 3D lookup table per mode for vkBasalt's lut effect.
COLOR_MODES = ("vivid", "warm", "cool", "cinema", "esports")
LUT_SIZE = 17


def _luma(r: float, g: float, b: float) -> float:
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _saturate(rgb, amount: float):
    y = _luma(*rgb)
    return tuple(y + (c - y) * amount for c in rgb)


def _contrast(c: float, amount: float) -> float:
    return 0.5 + (c - 0.5) * amount


def color_transform(mode: str, r: float, g: float, b: float):
    """One colour of a mode, inputs and outputs in 0..1."""
    if mode == "vivid":  # GameVisual Vivid: richer colours, a touch more contrast
        out = tuple(_contrast(c, 1.06) for c in _saturate((r, g, b), 1.3))
    elif mode == "warm":  # lower colour temperature: blue and some green down
        out = (r, g * 0.97, b * 0.86)
    elif mode == "cool":  # higher colour temperature: red and some green down
        out = (r * 0.88, g * 0.96, b)
    elif mode == "cinema":  # film-like: softer colours, gentle S-curve, slightly warm
        sat = _saturate((r, g, b), 0.88)
        curve = tuple(c + 0.35 * ((c * c * (3 - 2 * c)) - c) for c in (min(1.0, max(0.0, x)) for x in sat))
        out = (curve[0], curve[1], curve[2] * 0.96)
    elif mode == "esports":  # shadows lifted so enemies in the dark stand out, a bit more colour
        lifted = tuple(max(0.0, c) ** 0.78 for c in (r, g, b))
        out = _saturate(lifted, 1.12)
    else:
        out = (r, g, b)
    return tuple(min(1.0, max(0.0, c)) for c in out)


def cube_text(mode: str, size: int = LUT_SIZE) -> str:
    """A .cube LUT as vkBasalt reads it: LUT_3D_SIZE, then one line per entry, red fastest."""
    lines = [f"# Ally Companion colour mode: {mode}", f"LUT_3D_SIZE {size}"]
    step = 1.0 / (size - 1)
    for bi in range(size):
        for gi in range(size):
            for ri in range(size):
                o = color_transform(mode, ri * step, gi * step, bi * step)
                lines.append(f"{o[0]:.6f} {o[1]:.6f} {o[2]:.6f}")
    return "\n".join(lines) + "\n"


def vkbasalt_conf_dir(home: str) -> str:
    return os.path.join(home, ".config", "vkBasalt")


def vkbasalt_conf_path(home: str, sharpen: bool, mode: str = "") -> str:
    """ally-companion.conf (sharpening), ally-companion-<mode>.conf, ally-companion-<mode>-cas.conf."""
    name = "ally-companion" + (f"-{mode}" if mode else "") + ("-cas" if sharpen and mode else "")
    return os.path.join(vkbasalt_conf_dir(home), name + ".conf")


def write_vkbasalt_conf(home: str, sharpness: float) -> str:
    """Every combination of sharpening and colour mode, so a game's launch options only name a file."""
    s = max(0.0, min(1.0, float(sharpness)))
    head = "# Written by Ally Companion\n"
    cas = f"casSharpness = {s:.2f}\n"
    path = vkbasalt_conf_path(home, True)
    write_atomic(path, (head + "effects = cas\n" + cas + "toggleKey = Home\n").encode(), 0o644)
    for mode in COLOR_MODES:
        lut = os.path.join(vkbasalt_conf_dir(home), "luts", f"ally-companion-{mode}.cube")
        text = cube_text(mode).encode()
        try:
            current = open(lut, "rb").read()
        except OSError:
            current = b""
        if current != text:
            write_atomic(lut, text, 0o644)
        write_atomic(vkbasalt_conf_path(home, False, mode),
                     (head + "effects = lut\n" + f"lutFile = {lut}\n" + "toggleKey = Home\n").encode(), 0o644)
        write_atomic(vkbasalt_conf_path(home, True, mode),
                     (head + "effects = cas:lut\n" + cas + f"lutFile = {lut}\n" + "toggleKey = Home\n").encode(), 0o644)
    return path


# ------------------------------------------------------------------ GE-Proton
def compat_dir(home: str) -> str:
    return os.path.join(steam_root(home), "compatibilitytools.d")


# Compatibility tools that carry the FSR 4 upgrade (PROTON_FSR4_UPGRADE): GE-Proton, proton-cachyos
# and Proton-EM, whoever installed them (this plugin, ProtonUp-Qt, ProtonPlus, the distribution).
FSR4_TOOL = re.compile(r"ge-?proton|proton-?ge|cachyos|proton-?em\b|^em-\d", re.I)


def compat_dirs(home: str) -> list:
    """Every compatibilitytools.d Steam reads, without duplicates, the one we install into first."""
    cands = [compat_dir(home)]
    for rel in (".steam/root", ".local/share/Steam", ".steam/steam", ".steam/debian-installation",
                ".var/app/com.valvesoftware.Steam/data/Steam", ".var/app/com.valvesoftware.Steam/.local/share/Steam"):
        cands.append(os.path.join(home, rel, "compatibilitytools.d"))
    cands += ["/usr/share/steam/compatibilitytools.d", "/usr/local/share/steam/compatibilitytools.d"]
    out, seen = [], set()
    for d in cands:
        real = os.path.realpath(d)
        if real not in seen:
            seen.add(real)
            out.append(d)
    return out


def _vdf_tokens(text: str):
    """Quoted strings and braces of a KeyValues file; // comments skipped."""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j, buf = i + 1, []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    j += 1
                buf.append(text[j])
                j += 1
            yield "".join(buf)
            i = j + 1
        elif c in "{}":
            yield c
            i += 1
        elif text.startswith("//", i):
            nl = text.find("\n", i)
            i = n if nl < 0 else nl + 1
        else:
            i += 1


def compat_tool_names(vdf_text: str) -> list:
    """(internal name, display name) pairs of a compatibilitytool.vdf."""
    toks = list(_vdf_tokens(vdf_text))
    out = []
    for k, tok in enumerate(toks):
        if tok.lower() != "compat_tools" or k + 1 >= len(toks) or toks[k + 1] != "{":
            continue
        depth, j = 1, k + 2
        while j < len(toks) and depth:
            t = toks[j]
            if t == "}":
                depth -= 1
            elif t == "{":
                depth += 1
            elif depth == 1 and j + 1 < len(toks) and toks[j + 1] == "{":
                name, display, d2, m = t, t, 1, j + 2
                while m < len(toks) and d2:
                    if toks[m] == "{":
                        d2 += 1
                    elif toks[m] == "}":
                        d2 -= 1
                    elif d2 == 1 and toks[m].lower() == "display_name" and m + 1 < len(toks):
                        display = toks[m + 1]
                    m += 1
                out.append((name, display))
                j = m
                continue
            j += 1
        break
    return out


def _version_key(name: str) -> list:
    return [int(x) for x in re.findall(r"\d+", name)]


def proton_tools(home: str) -> list:
    """Installed compatibility tools that can do the FSR 4 upgrade, newest first within each kind."""
    tools = []
    for d in compat_dirs(home):
        try:
            entries = sorted(os.listdir(d))
        except OSError:
            continue
        for entry in entries:
            path = os.path.join(d, entry)
            if entry.startswith(".") or not os.path.isdir(path):
                continue
            names = []
            try:
                with open(os.path.join(path, "compatibilitytool.vdf"), encoding="utf-8", errors="replace") as f:
                    names = compat_tool_names(f.read(65536))
            except OSError:
                pass
            if not names and os.path.isfile(os.path.join(path, "proton")):
                names = [(entry, entry)]
            for name, display in names:
                if not (FSR4_TOOL.search(name) or FSR4_TOOL.search(display) or FSR4_TOOL.search(entry)):
                    continue
                kind = "ge" if re.search(r"ge-?proton|proton-?ge", f"{name} {display} {entry}", re.I) else \
                    "cachyos" if re.search(r"cachyos", f"{name} {display} {entry}", re.I) else "em"
                tools.append({"name": name, "display": display, "dir": entry, "path": path, "kind": kind,
                              "ours": os.path.realpath(d) == os.path.realpath(compat_dir(home)) and bool(GE_TAG.match(entry))})
    order = {"ge": 0, "cachyos": 1, "em": 2}
    tools.sort(key=lambda t: (order[t["kind"]], [-x for x in _version_key(t["name"])]))
    return tools


def ge_installed(home: str) -> list:
    """GE-Proton releases in the folder this plugin installs into (what it may update or remove)."""
    d = compat_dir(home)
    try:
        names = [n for n in os.listdir(d) if GE_TAG.match(n) and os.path.isfile(os.path.join(d, n, "proton"))]
    except OSError:
        return []
    return sorted(names, key=_version_key, reverse=True)


def ge_status(home: str) -> dict:
    tools = proton_tools(home)
    return {"installed": bool(tools), "versions": ge_installed(home), "tools": tools,
            "searched": compat_dirs(home), "installDir": compat_dir(home)}


def ge_latest_tag() -> str:
    r = subprocess.run(["curl", "-sS", "-o", "/dev/null", "--max-time", "20", "-A", UA, "-w", "%{redirect_url}",
                        f"https://github.com/{GE_REPO}/releases/latest"], capture_output=True, text=True)
    m = re.search(r"/releases/tag/(GE-Proton\d+-\d+)$", r.stdout.strip())
    if not m:
        raise RuntimeError("could not find the latest GE-Proton release" + (f" ({r.stderr.strip()[:120]})" if r.stderr.strip() else ""))
    return m.group(1)


def check_ge_members(members, tag: str, strict: bool = True) -> None:
    """Refuse an archive that could write outside its own folder.

    Proton carries symbolic links that point outside itself on purpose (the template prefix's
    dosdevices/z: -> /, like every Wine prefix), so a link's target is not checked: a link is only a
    name on disk. What is refused is anything that would make the unpacking write elsewhere: names
    outside <tag>/, "..", hard links to anything but an earlier file of the archive, device files
    and, when `strict` (no tarfile "tar" filter to resolve paths while unpacking), a member below a
    link or a name used twice.
    """
    seen, links, files = set(), set(), set()
    for member in members:
        name = member.name.rstrip("/")
        parts = name.split("/")
        if member.name.startswith("/") or parts[0] != tag or any(p in ("", ".", "..") for p in parts[1:]):
            raise RuntimeError(f"unexpected path in GE-Proton archive: {member.name}")
        if strict and name in seen and not member.isdir():
            raise RuntimeError(f"unexpected duplicate in GE-Proton archive: {member.name}")
        seen.add(name)
        for i in range(1, len(parts) if strict else 0):
            if "/".join(parts[:i]) in links:
                raise RuntimeError(f"unexpected path below a link in GE-Proton archive: {member.name}")
        if member.isdev() or member.isfifo():
            raise RuntimeError("device file in GE-Proton archive")
        if member.issym():
            if "\0" in member.linkname:
                raise RuntimeError(f"unexpected link in GE-Proton archive: {member.name}")
            links.add(name)
        elif member.islnk():
            if member.linkname.rstrip("/") not in files:
                raise RuntimeError(f"unexpected link in GE-Proton archive: {member.name}")
            files.add(name)
        elif member.isfile():
            files.add(name)
        elif not member.isdir():
            raise RuntimeError(f"unexpected member type in GE-Proton archive: {member.name}")


def ge_install(home: str) -> dict:
    tag = ge_latest_tag()
    dest_root = compat_dir(home)
    if tag in ge_installed(home):
        return ge_status(home)
    os.makedirs(dest_root, exist_ok=True)
    base = f"https://github.com/{GE_REPO}/releases/download/{tag}/"
    with tempfile.TemporaryDirectory(dir=dest_root, prefix=".ally-companion-") as tmp:
        arc = os.path.join(tmp, f"{tag}.tar.gz")
        sums = os.path.join(tmp, f"{tag}.sha512sum")
        download(base + f"{tag}.sha512sum", sums, 4096, 60)
        expected = open(sums, encoding="utf-8").read().split()[0]
        if not re.fullmatch(r"[0-9a-fA-F]{128}", expected):
            raise RuntimeError("GE-Proton checksum file is malformed")
        download(base + f"{tag}.tar.gz", arc)
        check_hash(arc, "sha512", expected)
        out = os.path.join(tmp, "x")
        os.makedirs(out)
        with tarfile.open(arc, "r:gz") as t:
            members = t.getmembers()
            has_filter = hasattr(tarfile, "tar_filter")
            check_ge_members(members, tag, strict=not has_filter)
            if has_filter:
                # "tar" keeps Proton's links as they are but still refuses to write outside `out`;
                # "data" would refuse the prefix's z: -> / link and fail every GE-Proton release
                try:
                    t.extractall(out, members=members, filter="tar")
                except tarfile.FilterError as e:
                    raise RuntimeError(f"unexpected path in GE-Proton archive: {e}") from None
            else:
                t.extractall(out, members=members)  # every member checked above
        os.remove(arc)
        os.replace(os.path.join(out, tag), os.path.join(dest_root, tag))
    return ge_status(home)


def ge_remove(home: str, name: str = "") -> dict:
    if not GE_TAG.match(name or ""):
        raise RuntimeError("which GE-Proton version?")
    path = os.path.join(compat_dir(home), name)
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    return ge_status(home)


TOOLS = {
    "lsfg": (lsfg_status, lsfg_install, lsfg_remove),
    "vkbasalt": (vkbasalt_status, vkbasalt_install, vkbasalt_remove),
    "geproton": (ge_status, ge_install, ge_remove),
}


def main(argv) -> int:
    if len(argv) < 2:
        print(json.dumps({"ok": False, "error": "usage: install|remove|status|conf <tool> [arg]"}))
        return 2
    op, tool = argv[0], argv[1]
    home = os.environ.get("HOME") or os.path.expanduser("~")
    try:
        if op == "conf" and tool == "vkbasalt":
            result = {"path": write_vkbasalt_conf(home, float(argv[2]))}
        elif op == "status" and tool == "all":
            result = {k: v[0](home) for k, v in TOOLS.items()}
        elif tool in TOOLS and op in ("status", "install", "remove"):
            fn = TOOLS[tool][("status", "install", "remove").index(op)]
            result = fn(home, *argv[2:3]) if op == "remove" and tool == "geproton" else fn(home)
        else:
            raise RuntimeError(f"unknown request {op} {tool}")
        print(json.dumps({"ok": True, "result": result}))
        return 0
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(e)}))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
