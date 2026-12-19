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
    (tmp_path / ".steam/root/steamapps").mkdir(parents=True, exist_ok=True)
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


def test_ge_proton_keeps_the_prefix_links_that_point_outside(tmp_path, monkeypatch):
    """Every GE-Proton release has default_pfx/dosdevices/z: -> / (found on the device, 0.8.0)."""
    pfx = "GE-Proton11-19/files/share/default_pfx"
    tag = _ge_setup(tmp_path, monkeypatch, {"GE-Proton11-19/proton": b"#!/bin/sh\n",
                                            f"{pfx}/drive_c/windows/x.dll": b"dll",
                                            f"{pfx}/dosdevices/c:": (tarfile.SYMTYPE, "../drive_c"),
                                            f"{pfx}/dosdevices/z:": (tarfile.SYMTYPE, "/")})
    st = toolinst.ge_install(str(tmp_path))
    assert st["versions"] == [tag] and st["installed"]
    z = os.path.join(st["installDir"], tag, "files/share/default_pfx/dosdevices/z:")
    assert os.path.islink(z) and os.readlink(z) == "/"


@pytest.mark.parametrize("entries", [
    {"GE-Proton11-19/proton": b"x", "other/evil": b"x"},
    {"GE-Proton11-19/proton": b"x", "GE-Proton11-19/../../evil": b"x"},
    {"GE-Proton11-19/proton": b"x", "/GE-Proton11-19/abs": b"x"},
    {"GE-Proton11-19/proton": b"x", "GE-Proton11-19/hard": (tarfile.LNKTYPE, "/etc/passwd")},
    {"GE-Proton11-19/proton": b"x", "GE-Proton11-19/hard": (tarfile.LNKTYPE, "GE-Proton11-19/later")},
    {"GE-Proton11-19/proton": b"x", "GE-Proton11-19/up": (tarfile.SYMTYPE, "/tmp"), "GE-Proton11-19/up/evil": b"x"},
])
def test_ge_proton_archive_with_unexpected_paths_is_refused(tmp_path, monkeypatch, entries):
    _ge_setup(tmp_path, monkeypatch, entries)
    with pytest.raises(RuntimeError, match="unexpected"):
        toolinst.ge_install(str(tmp_path))
    assert toolinst.ge_installed(str(tmp_path)) == []


def test_writing_through_a_link_is_refused_with_and_without_the_tar_filter(tmp_path, monkeypatch):
    entries = {"GE-Proton11-19/proton": b"x", "GE-Proton11-19/up": (tarfile.SYMTYPE, str(tmp_path / "outside")),
               "GE-Proton11-19/up/evil": b"x"}
    (tmp_path / "outside").mkdir()
    for strict in (True, False):
        if not strict and not hasattr(tarfile, "tar_filter"):
            continue
        monkeypatch.setattr(toolinst, "check_ge_members",
                            lambda m, tag, strict=True, _s=strict, _f=toolinst.check_ge_members: _f(m, tag, _s))
        _ge_setup(tmp_path, monkeypatch, entries)
        with pytest.raises(Exception):
            toolinst.ge_install(str(tmp_path))
        assert not (tmp_path / "outside/evil").exists()
        monkeypatch.undo()


VDF = """"compatibilitytools"
{
  "compat_tools"
  {
    "%s" // Internal name of this tool
    {
      "install_path" "."
      "display_name" "%s"
      "from_oslist"  "windows"
      "to_oslist"    "linux"
    }
  }
}
"""


def test_compat_tool_names_from_the_vdf():
    assert toolinst.compat_tool_names(VDF % ("GE-Proton10-28", "GE-Proton10-28")) == [("GE-Proton10-28", "GE-Proton10-28")]
    assert toolinst.compat_tool_names(VDF % ("proton-cachyos-10.0-20251222-slr", "proton-cachyos (10.0, slr)")) == \
        [("proton-cachyos-10.0-20251222-slr", "proton-cachyos (10.0, slr)")]
    assert toolinst.compat_tool_names("garbage") == []


def test_tools_from_protonup_and_others_are_found(tmp_path, monkeypatch):
    """ProtonUp-Qt and ProtonPlus install into ~/.steam/root/compatibilitytools.d, which on SteamOS is
    ~/.local/share/Steam; the flatpak Steam and the distribution's folder count too."""
    steam = tmp_path / ".local/share/Steam"
    (steam / "steamapps").mkdir(parents=True)
    (tmp_path / ".steam").mkdir()
    os.symlink(steam, tmp_path / ".steam/root")
    os.symlink(steam, tmp_path / ".steam/steam")
    for d, name in ((steam / "compatibilitytools.d/GE-Proton10-28", "GE-Proton10-28"),
                    (steam / "compatibilitytools.d/GE-Proton11-19", "GE-Proton11-19"),
                    (tmp_path / ".var/app/com.valvesoftware.Steam/data/Steam/compatibilitytools.d/cachy",
                     "proton-cachyos-10.0-20251222-slr"),
                    (steam / "compatibilitytools.d/Proton-Experimental-custom", "Proton-Experimental-custom")):
        d.mkdir(parents=True)
        (d / "compatibilitytool.vdf").write_text(VDF % (name, name))
        (d / "proton").write_text("x")
    (steam / "compatibilitytools.d/GE-Proton9-1").mkdir()  # no vdf: the folder name and its proton script
    (steam / "compatibilitytools.d/GE-Proton9-1/proton").write_text("x")
    (steam / "compatibilitytools.d/.ally-companion-tmp").mkdir()  # an unfinished install
    st = toolinst.ge_status(str(tmp_path))
    assert st["installed"]
    assert [t["name"] for t in st["tools"]] == ["GE-Proton11-19", "GE-Proton10-28", "GE-Proton9-1",
                                                 "proton-cachyos-10.0-20251222-slr"]
    assert st["versions"] == ["GE-Proton11-19", "GE-Proton10-28", "GE-Proton9-1"]
    assert len(st["searched"]) == len({os.path.realpath(d) for d in st["searched"]})
    assert st["installDir"] == str(steam / "compatibilitytools.d")


def test_vkbasalt_colour_modes_and_luts(tmp_path):
    toolinst.write_vkbasalt_conf(str(tmp_path), 0.3)
    confs = graphics.vkbasalt_confs(str(tmp_path))
    assert confs[""]["cas"] == toolinst.vkbasalt_conf_path(str(tmp_path), True)
    assert tuple(graphics.COLOR_MODES) == tuple(toolinst.COLOR_MODES)
    for mode in toolinst.COLOR_MODES:
        plain, cas = open(confs[mode]["plain"]).read(), open(confs[mode]["cas"]).read()
        assert "effects = lut" in plain and "casSharpness" not in plain
        assert "effects = cas:lut" in cas and "casSharpness = 0.30" in cas
        lut = [l for l in plain.splitlines() if l.startswith("lutFile = ")][0][len("lutFile = "):]
        lines = open(lut).read().splitlines()
        assert "LUT_3D_SIZE 17" in lines
        data = [l for l in lines if l[:1].isdigit()]
        assert len(data) == 17 ** 3
        assert all(0.0 <= float(x) <= 1.0 for l in data for x in l.split())
    # identity at the corners stays black; no mode turns black into a colour
    for mode in toolinst.COLOR_MODES:
        assert toolinst.color_transform(mode, 0, 0, 0) == (0.0, 0.0, 0.0)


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
