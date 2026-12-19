"""Graphics tools: the user-space installer (toolinst.py) and the graphics module."""
import asyncio
import gzip
import hashlib
import io
import json
import os
import sys
import tarfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "py_modules", "allycompanion"))
import toolinst  # noqa: E402  (a standalone script, run as the user)

from allycompanion.modules import graphics  # noqa: E402


def _tar(entries, mode="w:xz"):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=mode) as t:
        for name, data in entries.items():
            if isinstance(data, tuple):  # (type, linkname)
                info = tarfile.TarInfo(name)
                info.type, info.linkname = data
                t.addfile(info)
                continue
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _serve(monkeypatch, files):
    """download() copies from a dict url-suffix -> bytes."""
    def fake(url, dest, *a, **k):
        for suffix, data in files.items():
            if url.endswith(suffix):
                with open(dest, "wb") as f:
                    f.write(data)
                return
        raise RuntimeError(f"no fake for {url}")
    monkeypatch.setattr(toolinst, "download", fake)


def test_lsfg_install_checks_the_hash_and_places_the_files(tmp_path, monkeypatch):
    arc = _tar({"./lib/liblsfg-vk-layer.so": b"so", "./lib/liblsfg-vk-layer.x86.so": b"so32",
                "./share/vulkan/implicit_layer.d/VkLayer_LSFGVK_frame_generation.json": b"{}",
                "./bin/lsfg-vk-cli": b"cli", "./../../evil": b"x"})
    _serve(monkeypatch, {"lsfg-vk-2.0.0.tar.xz": arc})
    with pytest.raises(RuntimeError, match="checksum"):
        toolinst.lsfg_install(str(tmp_path))
    monkeypatch.setitem(toolinst.LSFG, "sha256", hashlib.sha256(arc).hexdigest())
    st = toolinst.lsfg_install(str(tmp_path))
    assert st["installed"] and st["version"] == "2.0.0"
    assert (tmp_path / ".local/lib/liblsfg-vk-layer.so").read_bytes() == b"so"
    assert os.access(tmp_path / ".local/bin/lsfg-vk-cli", os.X_OK)
    assert not (tmp_path.parent / "evil").exists()
    assert not toolinst.lsfg_remove(str(tmp_path))["installed"]
    assert not (tmp_path / ".local/lib/liblsfg-vk-layer.so").exists()


def test_lossless_scaling_branch_and_dll(tmp_path):
    lib = tmp_path / ".local/share/Steam"
    (lib / "steamapps/common/Lossless Scaling").mkdir(parents=True)
    (lib / "steamapps/appmanifest_993090.acf").write_text('"AppState"\n{\n "UserConfig"\n {\n  "BetaKey" "beta"\n }\n}\n')
    st = toolinst.lossless_status(str(tmp_path))
    assert st["installed"] and st["branch"] == "beta" and not st["branchOk"] and st["dll"] is None
    (lib / "steamapps/appmanifest_993090.acf").write_text('"UserConfig" { "BetaKey" "lsfg-vk" }')
    (lib / "steamapps/common/Lossless Scaling/lsfg-vk.dll").write_bytes(b"dll")
    st = toolinst.lossless_status(str(tmp_path))
    assert st["branchOk"] and st["dll"].endswith("lsfg-vk.dll")


def _deb(data_tar_gz):
    out = b"!<arch>\n"
    for name, data in ((b"debian-binary", b"2.0\n"), (b"data.tar.gz", data_tar_gz)):
        out += name.ljust(16) + b"0".ljust(12) + b"0".ljust(6) + b"0".ljust(6) + b"100644".ljust(8) \
            + str(len(data)).encode().ljust(10) + b"`\n" + data + (b"\n" if len(data) % 2 else b"")
    return out


def test_vkbasalt_install_rewrites_the_library_path(tmp_path, monkeypatch):
    manifest = {"layer": {"name": "VK_LAYER_VKBASALT_post_processing", "library_path": "/usr/$LIB/vkbasalt/libvkbasalt.so"}}
    data = _tar({"./usr/lib/x86_64-linux-gnu/vkbasalt/libvkbasalt.so": b"lib",
                 "./usr/share/vulkan/implicit_layer.d/vkBasalt.json": json.dumps(manifest).encode()}, mode="w")
    deb = _deb(gzip.compress(data))
    monkeypatch.setattr(toolinst, "vkbasalt_system", lambda: False)
    monkeypatch.setitem(toolinst.VKBASALT, "sha256", hashlib.sha256(deb).hexdigest())
    _serve(monkeypatch, {".deb": deb})
    st = toolinst.vkbasalt_install(str(tmp_path))
    assert st["installed"] and st["ours"]
    m = json.loads((tmp_path / ".local/share/vulkan/implicit_layer.d/vkBasalt.ally-companion.json").read_text())
    assert m["layer"]["library_path"] == str(tmp_path / ".local/lib/vkbasalt/libvkbasalt.so")
    conf = toolinst.write_vkbasalt_conf(str(tmp_path), 0.7)
    assert "casSharpness = 0.70" in open(conf).read()
    assert not toolinst.vkbasalt_remove(str(tmp_path))["installed"]


def test_vkbasalt_from_the_system_is_used_as_is(tmp_path, monkeypatch):
    monkeypatch.setattr(toolinst, "vkbasalt_system", lambda: True)
    monkeypatch.setattr(toolinst, "download", lambda *a, **k: pytest.fail("no download"))
    st = toolinst.vkbasalt_install(str(tmp_path))
    assert st["installed"] and st["system"] and not st["ours"]


def _ge_setup(tmp_path, monkeypatch, entries):
    (tmp_path / ".steam/root/steamapps").mkdir(parents=True)
    tag = "GE-Proton11-19"
    arc = _tar(entries, mode="w:gz")
    sums = (hashlib.sha512(arc).hexdigest() + f"  {tag}.tar.gz\n").encode()
    monkeypatch.setattr(toolinst, "ge_latest_tag", lambda: tag)
    _serve(monkeypatch, {f"{tag}.tar.gz": arc, f"{tag}.sha512sum": sums})
    return tag


def test_ge_proton_install_and_remove(tmp_path, monkeypatch):
    tag = _ge_setup(tmp_path, monkeypatch, {"GE-Proton11-19/proton": b"#!/bin/sh\n", "GE-Proton11-19/files/x": b"1",
                                            "GE-Proton11-19/files/y": (tarfile.SYMTYPE, "x"),
                                            "GE-Proton11-19/files/z": (tarfile.LNKTYPE, "GE-Proton11-19/files/x")})
    st = toolinst.ge_install(str(tmp_path))
    assert st["versions"] == [tag]
    compat = os.path.realpath(tmp_path / ".steam/root") + "/compatibilitytools.d"
    assert sorted(os.listdir(compat)) == [tag]  # the temporary directory is gone
    assert toolinst.ge_remove(str(tmp_path), tag)["versions"] == []
    with pytest.raises(RuntimeError):
        toolinst.ge_remove(str(tmp_path), "../x")


@pytest.mark.parametrize("entries", [
    {"GE-Proton11-19/proton": b"x", "other/evil": b"x"},
    {"GE-Proton11-19/proton": b"x", "GE-Proton11-19/../../evil": b"x"},
    {"GE-Proton11-19/proton": b"x", "GE-Proton11-19/link": (tarfile.SYMTYPE, "/etc/passwd")},
])
def test_ge_proton_archive_with_unexpected_paths_is_refused(tmp_path, monkeypatch, entries):
    _ge_setup(tmp_path, monkeypatch, entries)
    with pytest.raises(RuntimeError, match="unexpected"):
        toolinst.ge_install(str(tmp_path))
    assert toolinst.ge_installed(str(tmp_path)) == []


def test_ge_proton_checksum_mismatch_is_refused(tmp_path, monkeypatch):
    tag = _ge_setup(tmp_path, monkeypatch, {"GE-Proton11-19/proton": b"x"})
    _serve(monkeypatch, {f"{tag}.tar.gz": b"tampered", f"{tag}.sha512sum": ("0" * 128 + "  x\n").encode()})
    with pytest.raises(RuntimeError, match="checksum"):
        toolinst.ge_install(str(tmp_path))


def test_main_prints_json(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert toolinst.main(["status", "all"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and set(out["result"]) == {"lsfg", "vkbasalt", "geproton"}
    assert toolinst.main(["install", "nope"]) == 1


# ------------------------------------------------------------------ module
def test_mesa_version_and_antilag():
    assert graphics.antilag_built_in("26.3.0") is True
    assert graphics.antilag_built_in("25.2.4") is False
    assert graphics.antilag_built_in(None) is None
    assert graphics.clean_sharpness(3) == 1.0 and graphics.clean_sharpness("x") == 0.4


def test_install_runs_in_the_background_and_reports(monkeypatch):
    from allycompanion.module import Context

    async def emit(e, p):
        pass
    m = graphics.Graphics()
    m.bind(dict(graphics.Graphics.defaults), Context(lambda: None, emit))
    calls = []
    monkeypatch.setattr(graphics, "helper", lambda *a, **k: calls.append(a) or {})

    async def scenario():
        await m.install("vkbasalt")
        assert m._busy == "vkbasalt"
        with pytest.raises(RuntimeError):
            await m.install("lsfg")  # one at a time
        for _ in range(50):
            if not m._busy:
                break
            await asyncio.sleep(0.01)
    asyncio.run(scenario())
    assert ("install", "vkbasalt") in calls and m.last_error == ""
    with pytest.raises(ValueError):
        asyncio.run(m.install("rm -rf"))
    with pytest.raises(ValueError):
        asyncio.run(m.remove("geproton", "../../x"))
