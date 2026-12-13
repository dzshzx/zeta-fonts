#!/usr/bin/env python3
"""构建 Zeta 跨端共享双族可变字体 ZetaSC-VF.ttc（Zeta Sans SC + Zeta Mono SC）。"""

from __future__ import annotations

import copy
import hashlib
import os
import time
import urllib.request
import zipfile
from pathlib import Path

from fontTools.ttLib import TTCollection, TTFont, newTable
from fontTools.ttLib.scaleUpem import scale_upem
from fontTools.ttLib.tables import otTables
from fontTools.ttLib.tables._f_v_a_r import NamedInstance
from fontTools.ttLib.tables._g_v_a_r import TupleVariation
from fontTools.varLib.instancer import instantiateVariableFont
from fontTools.varLib.models import VariationModel, normalizeValue, piecewiseLinearMap

VERSION = "1.000"
# 固定时间戳（2026-12-13T00:00:00Z 对应的 Mac Epoch 秒数）保证构建确定性。
FIXED_MAC_EPOCH = 3880051200

ROOT = Path(__file__).resolve().parent
CACHE_DIR = ROOT / "cache"
DIST_DIR = ROOT / "dist"

SOURCES = {
    "NotoSansSC-VF.ttf": (
        "https://raw.githubusercontent.com/notofonts/noto-cjk/f8d157532fbfaeda587e826d4cd5b21a49186f7c/Sans/Variable/TTF/Subset/NotoSansSC-VF.ttf",
        "d68bafcb48a2707749396aa12bbbd833cb70401f3a9a689fd2902c7e0d295964",
    ),
    "Inter-4.1.zip": (
        "https://github.com/rsms/inter/releases/download/v4.1/Inter-4.1.zip",
        "9883fdd4a49d4fb66bd8177ba6625ef9a64aa45899767dde3d36aa425756b11e",
    ),
    "MapleMonoNormalNL-Variable.zip": (
        "https://github.com/subframe7536/maple-font/releases/download/v7.9/MapleMonoNormalNL-Variable.zip",
        "fa7423c5377a587d2008209431ae16afaa49cee7dd75ca70c6c7f8632ca484b9",
    ),
}

# 中文排版全角标点保持使用 NotoSansSC，避免西文引号/破折号贴紧汉字。
KEEP_NOTO_PUNCT = {
    0x2014,  # —
    0x2018,  # ‘
    0x2019,  # ’
    0x201C,  # “
    0x201D,  # ”
    0x3000,  # 全角空格
}

WEIGHT_INSTANCES = [
    ("Thin", 100.0),
    ("ExtraLight", 200.0),
    ("Light", 300.0),
    ("Regular", 400.0),
    ("Medium", 500.0),
    ("SemiBold", 600.0),
    ("Bold", 700.0),
    ("ExtraBold", 800.0),
    ("Black", 900.0),
]

COPYRIGHT_TEXT = (
    "Copyright (c) 2014-2021 Adobe, 2016 The Inter Project Authors, "
    "2022 The Maple Mono Project Authors, 2026 Zeta Fonts Contributors."
)
LICENSE_TEXT = (
    "This Font Software is licensed under the SIL Open Font License, Version 1.1. "
    "This license is available with a FAQ at: http://scripts.sil.org/OFL"
)
LICENSE_URL = "http://scripts.sil.org/OFL"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_sources() -> tuple[Path, Path, Path]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    for filename, (url, want_sha) in SOURCES.items():
        dst = CACHE_DIR / filename
        if not dst.exists() or sha256_file(dst) != want_sha:
            print(f"Downloading {filename}...")
            tmp = dst.with_suffix(dst.suffix + ".part")
            urllib.request.urlretrieve(url, tmp)
            got_sha = sha256_file(tmp)
            if got_sha != want_sha:
                tmp.unlink(missing_ok=True)
                raise RuntimeError(f"{filename} SHA-256 mismatch: got {got_sha}, want {want_sha}")
            tmp.replace(dst)

    inter_ttf = CACHE_DIR / "InterVariable.ttf"
    if not inter_ttf.exists():
        with zipfile.ZipFile(CACHE_DIR / "Inter-4.1.zip") as zf:
            inter_ttf.write_bytes(zf.read("InterVariable.ttf"))

    maple_ttf = CACHE_DIR / "MapleMonoNormalNL[wght].ttf"
    if not maple_ttf.exists():
        with zipfile.ZipFile(CACHE_DIR / "MapleMonoNormalNL-Variable.zip") as zf:
            maple_ttf.write_bytes(zf.read("MapleMonoNormalNL[wght].ttf"))

    return CACHE_DIR / "NotoSansSC-VF.ttf", inter_ttf, maple_ttf


def load_noto_base(path: Path) -> TTFont:
    noto = TTFont(path)
    if "DSIG" in noto:
        del noto["DSIG"]
    for tag in ("glyf", "gvar", "hmtx", "vmtx", "cmap", "GSUB", "GPOS", "fvar", "avar", "name", "OS/2", "hhea", "post", "maxp"):
        if tag in noto:
            _ = noto[tag]
    return noto


def resample_latin_to_noto_avar(
    latin_path: Path,
    noto_avar_seg: dict[float, float],
    *,
    freeze_axes: dict[str, float] | None = None,
    target_mono_adv: int | None = None,
) -> tuple[TTFont, dict[str, list[TupleVariation]], dict[str, tuple[int, int]]]:
    orig = TTFont(latin_path)
    wght_axis = next(a for a in orig["fvar"].axes if a.axisTag == "wght")
    w_min, w_max = wght_axis.minValue, wght_axis.maxValue

    sample_weights = {100.0, 200.0, 300.0, 350.0, 400.0, 500.0, 600.0, 700.0, 800.0, 900.0}
    for u_in in noto_avar_seg:
        if u_in >= 0:
            sample_weights.add(round(100.0 + u_in * 800.0, 2))
    weights = sorted(sample_weights)

    design_locs, seen_coords, kept_weights = [], set(), []
    for w in weights:
        u_raw = normalizeValue(w, (100.0, 100.0, 900.0))
        u_des = piecewiseLinearMap(u_raw, noto_avar_seg)
        u_key = round(u_des, 6)
        if u_key in seen_coords:
            continue
        seen_coords.add(u_key)
        kept_weights.append(w)
        design_locs.append({"wght": u_des})

    masters: dict[float, TTFont] = {}
    for w in kept_weights:
        m = TTFont(latin_path)
        req = {"wght": min(max(w, w_min), w_max)}
        if freeze_axes:
            req.update(freeze_axes)
        instantiateVariableFont(m, req, inplace=True)
        if m["head"].unitsPerEm != 1000:
            scale_upem(m, 1000)
        if target_mono_adv is not None:
            sx = target_mono_adv / 600.0
            glyph_sx = min(1.0, sx * 1.03)
            for gname in m.getGlyphOrder():
                if gname == ".notdef":
                    continue
                adv, lsb = m["hmtx"][gname]
                if adv == 0:
                    continue
                g = m["glyf"][gname]
                cx_old, cx_new = adv / 2.0, target_mono_adv / 2.0
                if g.numberOfContours > 0:
                    coords = g.coordinates
                    for i, (x, y) in enumerate(coords):
                        coords[i] = (int(round((x - cx_old) * glyph_sx + cx_new)), y)
                    g.recalcBounds(m["glyf"])
                    m["hmtx"][gname] = (target_mono_adv, g.xMin)
                elif g.isComposite():
                    for comp in g.components:
                        if hasattr(comp, "x"):
                            comp.x = int(round((comp.x - cx_old) * glyph_sx + cx_new))
                    g.recalcBounds(m["glyf"])
                    m["hmtx"][gname] = (target_mono_adv, g.xMin if hasattr(g, "xMin") else int(round(lsb * sx)))
                else:
                    m["hmtx"][gname] = (target_mono_adv, 0)
        masters[w] = m

    model = VariationModel(design_locs, axisOrder=["wght"])
    default_font = masters[100.0]
    glyph_order = default_font.getGlyphOrder()

    new_gvar: dict[str, list[TupleVariation]] = {}
    new_hmtx: dict[str, tuple[int, int]] = {}
    for gname in glyph_order:
        new_hmtx[gname] = default_font["hmtx"][gname]
        coords_list = []
        ok, ref_len = True, None
        for w in kept_weights:
            mf = masters[w]
            coords, _ = mf["glyf"]._getCoordinatesAndControls(
                gname, mf["hmtx"].metrics, mf["vmtx"].metrics if "vmtx" in mf else None
            )
            if ref_len is None:
                ref_len = len(coords)
            elif len(coords) != ref_len:
                ok = False
                break
            coords_list.append(coords)
        if not ok or ref_len == 0:
            new_gvar[gname] = []
            continue
        deltas_list, supports = model.getDeltasAndSupports(coords_list)
        tvs = []
        for delta_coords, sup in zip(deltas_list[1:], supports[1:]):
            pts = [(int(round(x)), int(round(y))) for x, y in delta_coords]
            if any(p != (0, 0) for p in pts):
                tvs.append(TupleVariation(sup, pts))
        new_gvar[gname] = tvs

    return default_font, new_gvar, new_hmtx


def rename_composite_glyph(glyph, prefix: str) -> None:
    if glyph.isComposite():
        for comp in glyph.components:
            comp.glyphName = prefix + comp.glyphName


def port_tnum_and_kern(latin_font: TTFont, target_font: TTFont, prefix: str) -> None:
    if "GSUB" in latin_font and latin_font["GSUB"].table.FeatureList:
        lgsub = latin_font["GSUB"].table
        tnum_map = {}
        for fr in lgsub.FeatureList.FeatureRecord:
            if fr.FeatureTag != "tnum":
                continue
            for lidx in fr.Feature.LookupListIndex:
                lk = lgsub.LookupList.Lookup[lidx]
                if lk.LookupType == 1:
                    for st in lk.SubTable:
                        for k, v in st.mapping.items():
                            tnum_map[prefix + k] = prefix + v
        if tnum_map:
            tgsub = target_font["GSUB"].table
            st = otTables.SingleSubst()
            st.Format = 2
            st.mapping = tnum_map
            lk = otTables.Lookup()
            lk.LookupType = 1
            lk.LookupFlag = 0
            lk.SubTable = [st]
            lk.SubTableCount = 1
            new_lidx = len(tgsub.LookupList.Lookup)
            tgsub.LookupList.Lookup.append(lk)
            tgsub.LookupList.LookupCount = len(tgsub.LookupList.Lookup)

            feat = otTables.Feature()
            feat.FeatureParams = None
            feat.LookupListIndex = [new_lidx]
            feat.LookupCount = 1
            frec = otTables.FeatureRecord()
            frec.FeatureTag = "tnum"
            frec.Feature = feat
            new_fidx = len(tgsub.FeatureList.FeatureRecord)
            tgsub.FeatureList.FeatureRecord.append(frec)
            tgsub.FeatureList.FeatureCount = len(tgsub.FeatureList.FeatureRecord)
            for sr in tgsub.ScriptList.ScriptRecord:
                s = sr.Script
                if s.DefaultLangSys:
                    s.DefaultLangSys.FeatureIndex.append(new_fidx)
                    s.DefaultLangSys.FeatureCount = len(s.DefaultLangSys.FeatureIndex)
                for lsr in s.LangSysRecord:
                    lsr.LangSys.FeatureIndex.append(new_fidx)
                    lsr.LangSys.FeatureCount = len(lsr.LangSys.FeatureIndex)

    if "GPOS" in latin_font and latin_font["GPOS"].table.FeatureList:
        lgpos = latin_font["GPOS"].table
        tgpos = target_font["GPOS"].table
        kern_lookup_indices = []
        for fr in lgpos.FeatureList.FeatureRecord:
            if fr.FeatureTag != "kern":
                continue
            for lidx in fr.Feature.LookupListIndex:
                lk = copy.deepcopy(lgpos.LookupList.Lookup[lidx])
                if lk.LookupType != 2:
                    continue
                valid_sts = []
                for st in lk.SubTable:
                    if st.Format == 1:
                        st.Coverage.glyphs = [prefix + g for g in st.Coverage.glyphs]
                        for ps in st.PairSet:
                            for pvr in ps.PairValueRecord:
                                pvr.SecondGlyph = prefix + pvr.SecondGlyph
                                for vr in (pvr.Value1, pvr.Value2):
                                    if vr is not None:
                                        vr.XPlaDevice = vr.YPlaDevice = vr.XAdvDevice = vr.YAdvDevice = None
                        st.ValueFormat1 &= ~0x00F0
                        st.ValueFormat2 &= ~0x00F0
                        valid_sts.append(st)
                    elif st.Format == 2:
                        st.Coverage.glyphs = [prefix + g for g in st.Coverage.glyphs]
                        st.ClassDef1.classDefs = {prefix + g: c for g, c in st.ClassDef1.classDefs.items()}
                        st.ClassDef2.classDefs = {prefix + g: c for g, c in st.ClassDef2.classDefs.items()}
                        for cr1 in st.Class1Record:
                            for cr2 in cr1.Class2Record:
                                for vr in (cr2.Value1, cr2.Value2):
                                    if vr is not None:
                                        vr.XPlaDevice = vr.YPlaDevice = vr.XAdvDevice = vr.YAdvDevice = None
                        st.ValueFormat1 &= ~0x00F0
                        st.ValueFormat2 &= ~0x00F0
                        valid_sts.append(st)
                if valid_sts:
                    lk.SubTable = valid_sts
                    lk.SubTableCount = len(valid_sts)
                    new_lidx = len(tgpos.LookupList.Lookup)
                    tgpos.LookupList.Lookup.append(lk)
                    tgpos.LookupList.LookupCount = len(tgpos.LookupList.Lookup)
                    kern_lookup_indices.append(new_lidx)
        if kern_lookup_indices:
            added = False
            for fr in tgpos.FeatureList.FeatureRecord:
                if fr.FeatureTag == "kern":
                    fr.Feature.LookupListIndex.extend(kern_lookup_indices)
                    fr.Feature.LookupCount = len(fr.Feature.LookupListIndex)
                    added = True
            if not added:
                feat = otTables.Feature()
                feat.FeatureParams = None
                feat.LookupListIndex = kern_lookup_indices
                feat.LookupCount = len(kern_lookup_indices)
                frec = otTables.FeatureRecord()
                frec.FeatureTag = "kern"
                frec.Feature = feat
                new_fidx = len(tgpos.FeatureList.FeatureRecord)
                tgpos.FeatureList.FeatureRecord.append(frec)
                tgpos.FeatureList.FeatureCount = len(tgpos.FeatureList.FeatureRecord)
                for sr in tgpos.ScriptList.ScriptRecord:
                    s = sr.Script
                    if s.DefaultLangSys:
                        s.DefaultLangSys.FeatureIndex.append(new_fidx)
                        s.DefaultLangSys.FeatureCount = len(s.DefaultLangSys.FeatureIndex)
                    for lsr in s.LangSysRecord:
                        lsr.LangSys.FeatureIndex.append(new_fidx)
                        lsr.LangSys.FeatureCount = len(lsr.LangSys.FeatureIndex)


def finalize_metadata(font: TTFont, family_name: str, ps_name: str, *, is_mono: bool) -> None:
    name = font["name"]
    fvar = font["fvar"]
    name.names = [r for r in name.names if r.nameID >= 256]

    def set_name(nid: int, text: str) -> None:
        name.setName(text, nid, 3, 1, 0x0409)
        name.setName(text, nid, 1, 0, 0)

    set_name(0, COPYRIGHT_TEXT)
    set_name(1, family_name)
    set_name(2, "Regular")
    set_name(3, f"{VERSION};ZETA;{ps_name}")
    set_name(4, family_name)
    set_name(5, f"Version {VERSION}")
    set_name(6, ps_name)
    set_name(13, LICENSE_TEXT)
    set_name(14, LICENSE_URL)
    set_name(16, family_name)
    set_name(17, "Regular")
    set_name(25, ps_name)

    next_id = 300
    instances = []
    for label, wval in WEIGHT_INSTANCES:
        nid = next_id
        next_id += 1
        set_name(nid, label)
        inst = NamedInstance()
        inst.subfamilyNameID = nid
        inst.postscriptNameID = 0xFFFF
        inst.flags = 0
        inst.coordinates = {"wght": wval}
        instances.append(inst)
    fvar.instances = instances

    stat = newTable("STAT")
    st = otTables.STAT()
    st.Version = 0x00010001
    st.DesignAxisRecordSize = 8
    ax = otTables.AxisRecord()
    ax.AxisTag = "wght"
    ax.AxisNameID = fvar.axes[0].axisNameID
    ax.AxisOrdering = 0
    st.DesignAxisRecord = otTables.AxisRecordArray()
    st.DesignAxisRecord.Axis = [ax]
    st.DesignAxisCount = 1

    av_list = []
    for inst in instances:
        av = otTables.AxisValue()
        av.Format = 1
        av.AxisIndex = 0
        av.Flags = 0x0002 if inst.coordinates["wght"] == 400.0 else 0
        av.ValueNameID = inst.subfamilyNameID
        av.Value = inst.coordinates["wght"]
        av_list.append(av)
    st.AxisValueArray = otTables.AxisValueArray()
    st.AxisValueArray.AxisValue = av_list
    st.AxisValueCount = len(av_list)
    st.ElidedFallbackNameID = 2
    stat.table = st
    font["STAT"] = stat

    hh = font["hhea"]
    os2 = font["OS/2"]
    hh.ascent = 1000
    hh.descent = -250
    hh.lineGap = 0
    os2.sTypoAscender = 1000
    os2.sTypoDescender = -250
    os2.sTypoLineGap = 0
    os2.usWinAscent = 1160
    os2.usWinDescent = 300
    os2.sxHeight = 546
    os2.sCapHeight = 728
    os2.usWeightClass = 400
    if os2.version < 4:
        os2.version = 4
    os2.fsSelection = 0x00C0  # USE_TYPO_METRICS | REGULAR
    os2.panose.bProportion = 9 if is_mono else 0
    font["post"].isFixedPitch = 1 if is_mono else 0
    font["head"].created = FIXED_MAC_EPOCH
    font["head"].modified = FIXED_MAC_EPOCH


def build() -> Path:
    t0 = time.time()
    noto_path, inter_path, maple_path = ensure_sources()
    noto = load_noto_base(noto_path)
    avar_seg = noto["avar"].segments["wght"]

    print("Resampling Inter v4.1 (opsz=14, UPM 2048->1000)...")
    inter_def, inter_gvar, inter_hmtx = resample_latin_to_noto_avar(
        inter_path, avar_seg, freeze_axes={"opsz": 14.0}
    )
    print("Resampling Maple Mono Normal NL v7.9 (500:1000 strict 2:1)...")
    maple_def, maple_gvar, maple_hmtx = resample_latin_to_noto_avar(
        maple_path, avar_seg, target_mono_adv=500
    )

    # 合并共享字形表基底：完整简体 NotoSansSC + in_* (Inter) + mp_* (Maple Mono Normal NL)
    base = copy.deepcopy(noto)
    order = base.getGlyphOrder()
    for prefix, ldef, lgvar, lhmtx in [
        ("in_", inter_def, inter_gvar, inter_hmtx),
        ("mp_", maple_def, maple_gvar, maple_hmtx),
    ]:
        for g in ldef.getGlyphOrder():
            if g == ".notdef":
                continue
            ng = prefix + g
            order.append(ng)
            glyph = copy.deepcopy(ldef["glyf"][g])
            rename_composite_glyph(glyph, prefix)
            base["glyf"][ng] = glyph
            base["hmtx"][ng] = lhmtx[g]
            if "vmtx" in base:
                base["vmtx"][ng] = (1000, 880)
            base["gvar"].variations[ng] = lgvar.get(g, [])
    base.setGlyphOrder(order)
    if "HVAR" in base:
        del base["HVAR"]
    base["maxp"].numGlyphs = len(order)

    def make_face(prefix: str, ldef: TTFont, fam: str, ps: str, *, is_mono: bool) -> TTFont:
        f = copy.deepcopy(base)
        lcmap = ldef.getBestCmap()
        for table in f["cmap"].tables:
            if not table.isUnicode():
                continue
            for cp, lg in lcmap.items():
                if lg == ".notdef" or cp in KEEP_NOTO_PUNCT or (cp > 0xFFFF and table.format == 4):
                    continue
                table.cmap[cp] = prefix + lg
        port_tnum_and_kern(ldef, f, prefix)
        finalize_metadata(f, fam, ps, is_mono=is_mono)
        return f

    face_sans = make_face("in_", inter_def, "Zeta Sans SC", "ZetaSansSC", is_mono=False)
    face_mono = make_face("mp_", maple_def, "Zeta Mono SC", "ZetaMonoSC", is_mono=True)

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    out_ttc = DIST_DIR / "ZetaSC-VF.ttc"
    ttc = TTCollection()
    ttc.fonts = [face_sans, face_mono]
    ttc.save(out_ttc, shareTables=True)

    digest = sha256_file(out_ttc)
    (DIST_DIR / "SHA256SUMS.txt").write_text(f"{digest}  ZetaSC-VF.ttc\n", encoding="utf-8")
    size_mb = out_ttc.stat().st_size / (1024 * 1024)
    print(f"Built {out_ttc} ({size_mb:.2f} MB) in {time.time() - t0:.1f}s")
    print(f"SHA-256: {digest}")
    return out_ttc


if __name__ == "__main__":
    build()
