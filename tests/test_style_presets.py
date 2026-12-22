"""Tests for the global OriginPro publication style engine (engine.core.style)."""

from __future__ import annotations

import base64
import io
import json
import subprocess
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import matplotlib
import pytest

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from jsonschema import Draft202012Validator

from engine import __version__ as ENGINE_VERSION
from engine.core.export_bundle import (
    export_figure_bundle_zip,
    format_csv_bytes,
    write_csv_file,
)
from engine.core.plotting import matplotlib_render_context, save_figure_bytes
from engine.core.style import (
    DEFAULT_LEGEND_LOC,
    DEFAULT_PALETTE,
    DEFAULT_PRESET,
    PLOT_PALETTES,
    PLOT_PRESETS,
    SUPPORTED_LEGEND_LOCS,
    apply_origin_style,
    format_bode_freq_axis,
    format_bode_freq_tick,
    format_linear_tick,
    get_palette_colors,
    make_linear_tick_formatter,
    normalize_plot_style,
)
from engine.plugins.iv_dc.plotting import render_iv_figure

REPO_ROOT = Path(__file__).resolve().parent.parent
DATASET_SCHEMA = json.loads((REPO_ROOT / "schemas" / "dataset.schema.json").read_text(encoding="utf-8"))
PLOT_STYLE_SCHEMA = {
    "$schema": DATASET_SCHEMA["$schema"],
    "$defs": DATASET_SCHEMA["$defs"],
    "$ref": "#/$defs/plot_style",
}
PLOT_STYLE_VALIDATOR = Draft202012Validator(PLOT_STYLE_SCHEMA)


def test_import_style_module_does_not_load_matplotlib() -> None:
    code = (
        "import sys; "
        "import engine.core; "
        "import engine.core.style; "
        "import engine.core.export_bundle; "
        "import engine.core.plotting; "
        "import engine.core.json_safe; "
        "assert 'matplotlib' not in sys.modules; "
        "assert 'matplotlib.pyplot' not in sys.modules; "
        "assert 'scipy' not in sys.modules; "
        "assert 'pandas' not in sys.modules; "
        "assert 'numpy' not in sys.modules; "
        "assert 'xlrd' not in sys.modules"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_normalize_plot_style_presets_palettes_and_safe_defaults() -> None:
    default_style = normalize_plot_style(None)
    assert default_style["preset"] == DEFAULT_PRESET
    assert default_style["palette"] == DEFAULT_PALETTE
    PLOT_STYLE_VALIDATOR.validate(default_style)
    json.dumps(default_style, allow_nan=False)

    for preset_id in PLOT_PRESETS:
        norm = normalize_plot_style({"preset": preset_id})
        assert norm["preset"] == preset_id
        PLOT_STYLE_VALIDATOR.validate(norm)
        json.dumps(norm, allow_nan=False)

    for palette_id, expected_colors in PLOT_PALETTES.items():
        colors = get_palette_colors(palette_id)
        assert colors == list(expected_colors)
        assert all(c.startswith("#") and len(c) == 7 for c in colors)

    # Invalid / hostile values must fall back or clamp safely without NaN/Inf.
    sanitized = normalize_plot_style(
        {
            "preset": "nonexistent",
            "palette": "unknown",
            "format": "BMP",
            "dpi": 99999,
            "grid": "yes",  # type: ignore[dict-item]
            "font_size": float("nan"),
            "line_width": 99.0,
            "marker_size": 0.01,
            "figure_width_in": True,  # type: ignore[dict-item]
        }
    )
    assert sanitized["preset"] == DEFAULT_PRESET
    assert sanitized["palette"] == DEFAULT_PALETTE
    assert sanitized["format"] == "PNG"
    assert sanitized["dpi"] == PLOT_PRESETS[DEFAULT_PRESET]["dpi"]
    assert sanitized["grid"] is False
    assert sanitized["font_size"] == PLOT_PRESETS[DEFAULT_PRESET]["font_size"]
    assert sanitized["line_width"] == 6.0
    assert sanitized["marker_size"] == 1.0
    assert sanitized["figure_width_in"] == PLOT_PRESETS[DEFAULT_PRESET]["figure_width_in"]
    PLOT_STYLE_VALIDATOR.validate(sanitized)
    json.dumps(sanitized, allow_nan=False)


@pytest.mark.parametrize(
    ("style_input", "log_y", "legend_loc"),
    [
        ({"preset": "origin_publication", "grid": False, "ticks_in": True}, False, "best"),
        ({"preset": "presentation", "grid": True, "ticks_in": False, "box_frame": False}, False, "outside_right"),
        ({"preset": "compact_paper", "minor_ticks": True, "palette": "paul_tol"}, True, "none"),
    ],
)
def test_apply_origin_style_without_figure_leak(
    style_input: dict[str, object],
    log_y: bool,
    legend_loc: str,
) -> None:
    before = set(plt.get_fignums())
    fig, ax = plt.subplots()
    try:
        x = np.linspace(0.0, 2.0, 20)
        y = np.exp(x) if log_y else x * 2.0
        ax.plot(x, y, label="Série A")
        if log_y:
            ax.set_yscale("log")
        applied = apply_origin_style(
            fig,
            ax,
            style_input,
            xlabel="Tensão, V (V)",
            ylabel="Corrente, I (mA)",
            title="Teste Estilo",
            log_y=log_y,
            legend_loc=legend_loc,
        )
        assert applied["preset"] == style_input["preset"]
        assert ax.get_xlabel() == "Tensão, V (V)"
        assert ax.get_ylabel() == "Corrente, I (mA)"
        if style_input.get("box_frame") is False:
            assert not ax.spines["top"].get_visible()
            assert not ax.spines["right"].get_visible()
        else:
            assert ax.spines["top"].get_visible()
            assert ax.spines["right"].get_visible()
    finally:
        plt.close(fig)

    assert set(plt.get_fignums()) == before


def test_render_iv_figure_applies_plot_style_presets(tmp_path: Path) -> None:
    before = set(plt.get_fignums())
    v = np.linspace(-0.2, 1.0, 31)
    i = (-15.0 + 1e-5 * (np.exp(16.0 * v) - 1.0)) * 1e-3 * 0.1
    series = [{"label": "OPV-Preset", "voltage": v.tolist(), "current": i.tolist()}]

    svg_path = tmp_path / "compact_paper.svg"
    res_svg = render_iv_figure(
        series,
        mode="linear",
        plot_style={"preset": "compact_paper", "palette": "paul_tol", "grid": False},
        output_path=svg_path,
    )
    assert svg_path.is_file()
    assert b"<svg" in svg_path.read_bytes()
    assert res_svg["format"] == "SVG"
    assert res_svg["dpi"] == 600
    assert res_svg["plot_style"]["palette"] == "paul_tol"
    PLOT_STYLE_VALIDATOR.validate(res_svg["plot_style"])

    png_path = tmp_path / "presentation.png"
    res_png = render_iv_figure(
        series,
        mode="linear",
        plot_style={"preset": "presentation", "palette": "classic_lab", "dpi": 300, "format": "PNG"},
        output_path=png_path,
    )
    assert png_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert res_png["format"] == "PNG"
    assert res_png["dpi"] == 300
    assert res_png["plot_style"]["palette"] == "classic_lab"

    assert set(plt.get_fignums()) == before


@pytest.mark.parametrize("dpi", [0, 200, 1200, 300.5, True])
def test_render_rejects_unsupported_dpi(dpi: object) -> None:
    with pytest.raises(ValueError, match="DPI"):
        render_iv_figure(
            [{"voltage": [0.0, 1.0], "current": [0.0, 1e-3]}],
            dpi=dpi,  # type: ignore[arg-type]
        )


def test_render_rejects_invalid_format_and_destination(tmp_path: Path) -> None:
    series = [{"voltage": [0.0, 1.0], "current": [0.0, 1e-3]}]
    with pytest.raises(ValueError, match="Formato inválido"):
        render_iv_figure(series, fmt="BMP")
    with pytest.raises(ValueError, match="extensão"):
        render_iv_figure(series, fmt="PNG", output_path=tmp_path / "figure.svg")
    with pytest.raises(ValueError, match="diretório"):
        render_iv_figure(series, output_path=tmp_path / "missing" / "figure.png")

    existing = tmp_path / "existing.png"
    existing.write_bytes(b"keep")
    with pytest.raises(FileExistsError, match="já existe"):
        render_iv_figure(series, output_path=existing)
    assert existing.read_bytes() == b"keep"


def test_render_pdf_and_150_dpi_signature(tmp_path: Path) -> None:
    target = tmp_path / "figure.pdf"
    result = render_iv_figure(
        [{"voltage": [0.0, 1.0], "current": [0.0, 1e-3]}],
        fmt="PDF",
        dpi=150,
        output_path=target,
    )
    assert target.read_bytes().startswith(b"%PDF-")
    assert target.stat().st_size > 0
    assert result["dpi"] == 150


def test_linear_formatter_prevents_negative_zero_and_supports_decimal_comma() -> None:
    assert format_linear_tick(-0.0) == "0"
    assert format_linear_tick(1e-12) == "1e-12"
    assert format_linear_tick(1e-15) == "1e-15"
    assert format_linear_tick(-1e-16) == "-1e-16"
    assert format_linear_tick(0.30000000000000004) == "0.3"
    assert format_linear_tick(-1.25) == "-1.25"
    assert format_linear_tick(-0.0, decimal_comma=True) == "0"
    assert format_linear_tick(0.30000000000000004, decimal_comma=True) == "0,3"
    assert format_linear_tick(-1.25, decimal_comma=True) == "-1,25"
    assert format_linear_tick(float("nan")) == ""
    assert format_linear_tick(float("inf")) == ""

    fig, ax = plt.subplots()
    try:
        ax.set_ylim(-1.0, 1.0)
        macro_fmt = make_linear_tick_formatter(axis=ax.yaxis)
        assert macro_fmt(-1e-16, 0) == "0"
        ax.set_ylim(0.0, 1e-14)
        femto_fmt = make_linear_tick_formatter(axis=ax.yaxis)
        assert femto_fmt(2.5e-15, 0) == "2.5e-15"
    finally:
        plt.close(fig)


def test_apply_origin_style_preserves_log_locators_and_rcparams() -> None:
    import matplotlib.ticker as ticker

    orig_family = list(plt.rcParams["font.family"])
    fig, ax = plt.subplots()
    try:
        ax.loglog([1.0, 10.0, 100.0], [1e-12, 1e-10, 1e-8], label="Sub-pA")
        apply_origin_style(
            fig,
            ax,
            {"preset": "abnt_thesis", "minor_ticks": True},
            xlabel="f (Hz)",
            ylabel="I (A)",
        )
        assert not isinstance(ax.xaxis.get_minor_locator(), ticker.AutoMinorLocator)
        assert not isinstance(ax.yaxis.get_minor_locator(), ticker.AutoMinorLocator)
        assert list(plt.rcParams["font.family"]) == orig_family
    finally:
        plt.close(fig)


def test_matplotlib_render_context_is_thread_safe_and_scoped(tmp_path: Path) -> None:
    orig_family = list(plt.rcParams["font.family"])

    def _render(idx: int) -> bytes:
        style = {"font_family": "serif" if idx % 2 else "sans-serif", "preset": "origin_publication"}
        target = tmp_path / f"thread_{idx}.png"
        with matplotlib_render_context(style) as local_plt:
            fig = None
            try:
                fig, ax = local_plt.subplots(figsize=(3.0, 2.0), dpi=150)
                ax.plot([0.0, 1.0], [0.0, float(idx + 1)])
                apply_origin_style(fig, ax, style, xlabel="x", ylabel="y")
                return save_figure_bytes(fig, fmt="PNG", dpi=150, output_path=target)
            finally:
                if fig is not None:
                    local_plt.close(fig)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_render, range(6)))

    assert len(results) == 6
    assert all(data.startswith(b"\x89PNG\r\n\x1a\n") for data in results)
    assert list(plt.rcParams["font.family"]) == orig_family


def test_bode_frequency_formatter_and_axis_no_leak() -> None:
    assert format_bode_freq_tick(1e-3) == r"$10^{-3}$"
    assert format_bode_freq_tick(0.01) == "0.01"
    assert format_bode_freq_tick(0.01, decimal_comma=True) == "0,01"
    assert format_bode_freq_tick(1.0) == "1"
    assert format_bode_freq_tick(100.0) == "100"
    assert format_bode_freq_tick(1e3) == "1k"
    assert format_bode_freq_tick(2.5e3, decimal_comma=True) == "2,5k"
    assert format_bode_freq_tick(1e6) == "1M"
    assert format_bode_freq_tick(1e9) == "1G"
    assert format_bode_freq_tick(0.0) == ""
    assert format_bode_freq_tick(-10.0) == ""

    before = set(plt.get_fignums())
    fig, ax = plt.subplots()
    try:
        ax.semilogx([1e-3, 1e-1, 1e1, 1e3, 1e6], [0.0, -20.0, -45.0, -70.0, -85.0])
        format_bode_freq_axis(ax, decimal_comma=True, minor_ticks=True)
        assert ax.get_xscale() == "log"
        assert ax.xaxis.get_major_formatter()(1e3, 0) == "1k"
        assert ax.xaxis.get_major_formatter()(0.1, 0) == "0,1"
        assert ax.xaxis.get_major_formatter()(1e-3, 0) == r"$10^{-3}$"
    finally:
        plt.close(fig)
    assert set(plt.get_fignums()) == before


@pytest.mark.parametrize("legend_loc", ["outside_top", "outside_bottom", "hidden", "none", "outside_right"])
def test_legend_modes_and_extra_presets_with_grayscale_pub(legend_loc: str) -> None:
    assert "grayscale_pub" in PLOT_PALETTES
    assert set(SUPPORTED_LEGEND_LOCS) >= {"outside_top", "outside_bottom", "hidden", "outside_right", "none"}
    for preset in ("acs_single", "acs_double", "nature_single", "abnt_thesis"):
        assert preset in PLOT_PRESETS
        cfg = normalize_plot_style(
            {"preset": preset, "palette": "grayscale_pub", "legend_loc": legend_loc}
        )
        assert cfg["palette"] == "grayscale_pub"
        assert cfg["legend_loc"] == legend_loc
        PLOT_STYLE_VALIDATOR.validate(cfg)

    sanitized = normalize_plot_style({"legend_loc": "invalid_place", "decimal_comma": "yes"})
    assert sanitized["legend_loc"] == DEFAULT_LEGEND_LOC
    assert sanitized["decimal_comma"] is False

    before = set(plt.get_fignums())
    fig, ax = plt.subplots()
    try:
        ax.plot([0.0, 1.0], [-0.0, 2.0], label="Série 1")
        ax.plot([0.0, 1.0], [1.0, 3.0], label="Série 2")
        apply_origin_style(
            fig,
            ax,
            {"preset": "abnt_thesis", "palette": "grayscale_pub", "legend_loc": legend_loc},
            xlabel="Tempo (s)",
            ylabel="Corrente (A)",
            title="Curva ABNT",
        )
        if legend_loc in {"hidden", "none"}:
            assert ax.get_legend() is None
        else:
            assert ax.get_legend() is not None
        assert ax.xaxis.get_major_formatter()(-0.0, 0) == "0"
        assert ax.yaxis.get_major_formatter()(1.5, 0) == "1,5"
    finally:
        plt.close(fig)
    assert set(plt.get_fignums()) == before


def test_export_bundle_csv_intl_vs_excel_br_and_atomic_write(tmp_path: Path) -> None:
    headers = ["x", "y"]
    rows = [[-0.0, 1.25], [2.5, float("nan")], {"x": 3.0, "y": -0.75}, [1e-16, -2.5e-18]]

    intl_bytes = format_csv_bytes(headers, rows, dialect="intl")
    assert not intl_bytes.startswith(b"\xef\xbb\xbf")
    intl_text = intl_bytes.decode("utf-8")
    assert "x,y\n" in intl_text
    assert "0.0,1.25\n" in intl_text
    assert "2.5,\n" in intl_text
    assert "3.0,-0.75\n" in intl_text
    assert "1e-16,-2.5e-18\n" in intl_text

    br_bytes = format_csv_bytes(headers, rows, dialect="excel_br")
    assert br_bytes.startswith(b"\xef\xbb\xbf")
    br_text = br_bytes.decode("utf-8-sig")
    assert "x;y\r\n" in br_text
    assert "0,0;1,25\r\n" in br_text
    assert "2,5;\r\n" in br_text
    assert "3,0;-0,75\r\n" in br_text
    assert "1e-16;-2,5e-18\r\n" in br_text

    out_csv = tmp_path / "dados.csv"
    meta = write_csv_file(out_csv, headers, rows, dialect="excel_br")
    assert meta["dialect"] == "excel_br"
    assert meta["encoding"] == "utf-8-sig"
    assert meta["byte_size"] == len(br_bytes)
    assert out_csv.read_bytes() == br_bytes

    with pytest.raises(FileExistsError):
        write_csv_file(out_csv, headers, rows, dialect="intl", overwrite=False)
    assert out_csv.read_bytes() == br_bytes

    meta_over = write_csv_file(out_csv, headers, rows, dialect="intl", overwrite=True)
    assert meta_over["dialect"] == "intl"
    assert out_csv.read_bytes() == intl_bytes
    assert not list(tmp_path.glob("*.tmp"))
    assert not list(tmp_path.glob(".*.tmp"))


def test_export_bundle_zip_with_manifest_figures_and_zip_slip_guard(tmp_path: Path) -> None:
    png_disk = tmp_path / "fig_disk.png"
    png_bytes = b"\x89PNG\r\n\x1a\nfake-png"
    png_disk.write_bytes(png_bytes)
    svg_bytes = b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"

    zip_path = tmp_path / "bundle.zip"
    result = export_figure_bundle_zip(
        zip_path,
        figures=[
            {"label": "../escape/curva", "format": "PNG", "dpi": 300, "content": png_bytes},
            {"label": "espectro", "format": "SVG", "image_base64": base64.b64encode(svg_bytes).decode("ascii")},
            {"output_path": str(png_disk), "format": "PNG", "dpi": 600},
        ],
        csv_files=[
            {"filename": "tabela_br.csv", "headers": ["V", "I"], "rows": [[0.5, 1.2]], "dialect": "excel_br"}
        ],
        extra_files=[{"filename": "MANIFEST.json", "content": "ignored-collision", "mime_type": "text/plain"}],
        plugin_id="iv_dc",
        project_name="Amostra Teste",
        plot_style=normalize_plot_style({"preset": "abnt_thesis", "palette": "grayscale_pub"}),
        metadata={"note": float("nan")},
    )
    assert result["output_path"] == str(zip_path)
    assert result["format"] == "ZIP"
    assert result["file_count"] == 5
    json.dumps(result["manifest"], allow_nan=False)

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        assert "MANIFEST.json" in names
        assert all(".." not in name and not name.startswith("/") for name in names)
        manifest = json.loads(zf.read("MANIFEST.json").decode("utf-8"))
        assert manifest["schema_version"] == "1.0.0"
        assert manifest["app_version"] == ENGINE_VERSION
        assert manifest["plugin_id"] == "iv_dc"
        assert manifest["metadata"]["note"] is None
        assert len(manifest["files"]) == 5
        for entry in manifest["files"]:
            payload = zf.read(entry["arcname"])
            assert entry["byte_size"] == len(payload)
            assert len(entry["sha256"]) == 64

    case_bundle = export_figure_bundle_zip(
        None,
        figures=[
            {"arcname": "Figures/Plot.png", "format": "PNG", "content": png_bytes},
            {"arcname": "figures/plot.PNG", "format": "PNG", "content": png_bytes},
        ],
    )
    case_names = [entry["arcname"] for entry in case_bundle["manifest"]["files"]]
    assert len({name.casefold() for name in case_names}) == 2
    assert case_names[0] == "Figures/Plot.png"
    assert case_names[1] == "figures/plot_2.PNG"

    mem_bundle = export_figure_bundle_zip(
        None,
        figures=[{"label": "mem", "format": "PNG", "content": png_bytes}],
    )
    assert mem_bundle["output_path"] is None
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(mem_bundle["zip_base64"])), "r") as zf:
        assert "MANIFEST.json" in zf.namelist()
        assert "figures/mem.png" in zf.namelist()

    assert not list(tmp_path.glob("*.tmp"))
    assert not list(tmp_path.glob(".*.tmp"))
