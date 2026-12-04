"""
QUEST — UI Theme & Design System (Phase 0 foundation)
=====================================================
Single source of truth for the redesigned look & feel:

- Design tokens (colours, type, spacing, radius, motion) as CSS variables
- Two themes — 'light' (calm) and 'dark' (refined) — swappable at runtime
- Base Streamlit overrides that flatten the old "gaming" aesthetic
- Reusable component helpers that return HTML strings

Usage (in app.py):
    import ui_theme
    ui_theme.init_theme()          # once, near the top, after auth
    st.markdown(ui_theme.css(), unsafe_allow_html=True)
    st.markdown(ui_theme.metric_card("Invested", "₹40,576"), unsafe_allow_html=True)

Nothing here touches portfolio logic — it is pure presentation.
"""

from __future__ import annotations

try:
    import streamlit as st
except ImportError:  # allows import in tests without Streamlit runtime
    st = None


# =====================================================================
# Design tokens — palettes sharing the same variable names
# =====================================================================
DARK_VARIANTS = {
    "classic": {
        "bg":          "#0F1115",
        "surface":     "#16181D",
        "surface_2":   "#1C1F25",
        "border":      "#262A31",
        "border_2":    "#2E333B",
        "text":        "#F1F3F5",
        "text_2":      "#B7BCC4",
        "text_3":      "#7E8590",
        "accent":      "#5DCAA5",   # brand teal
        "accent_weak": "#1D3A33",
        "pos":         "#5DCAA5",   # gains
        "neg":         "#F0997B",   # losses (calm coral, not alarm-red)
        "warn":        "#EF9F27",
        "warn_weak":   "#2A1F0E",
        "neg_weak":    "#2A1A1A",
        "pos_weak":    "#16271F",
    },
    "midnight": {
        "bg":          "#000000",
        "surface":     "#0D0E11",
        "surface_2":   "#15161A",
        "border":      "#1E2025",
        "border_2":    "#282B33",
        "text":        "#F1F3F5",
        "text_2":      "#B0B5BF",
        "text_3":      "#717682",
        "accent":      "#5DCAA5",
        "accent_weak": "#142923",
        "pos":         "#5DCAA5",
        "neg":         "#F0997B",
        "warn":        "#EF9F27",
        "warn_weak":   "#231A0B",
        "neg_weak":    "#241515",
        "pos_weak":    "#112019",
    },
    "void": {
        "bg":          "#10121A",
        "surface":     "#181A21",
        "surface_2":   "#1D212E",
        "border":      "#272C3D",
        "border_2":    "#32384D",
        "text":        "#F0F2F8",
        "text_2":      "#B2B9CB",
        "text_3":      "#778097",
        "accent":      "#5DCAA5",
        "accent_weak": "#183636",
        "pos":         "#5DCAA5",
        "neg":         "#F0997B",
        "warn":        "#EF9F27",
        "warn_weak":   "#271F10",
        "neg_weak":    "#281B20",
        "pos_weak":    "#132824",
    },
    "graphite": {
        "bg":          "#0E0E0E",
        "surface":     "#161616",
        "surface_2":   "#1E1E1E",
        "border":      "#2A2A2A",
        "border_2":    "#363636",
        "text":        "#F2F2F2",
        "text_2":      "#B8B8B8",
        "text_3":      "#7D7D7D",
        "accent":      "#5DCAA5",
        "accent_weak": "#1C3730",
        "pos":         "#5DCAA5",
        "neg":         "#F0997B",
        "warn":        "#EF9F27",
        "warn_weak":   "#271E0E",
        "neg_weak":    "#281A1A",
        "pos_weak":    "#15261F",
    },
    "plum": {
        "bg":          "#120E13",
        "surface":     "#1C181D",
        "surface_2":   "#252128",
        "border":      "#332A37",
        "border_2":    "#413646",
        "text":        "#F5F1F6",
        "text_2":      "#C1B6C4",
        "text_3":      "#86798A",
        "accent":      "#5DCAA5",
        "accent_weak": "#233433",
        "pos":         "#5DCAA5",
        "neg":         "#F0997B",
        "warn":        "#EF9F27",
        "warn_weak":   "#2B1D12",
        "neg_weak":    "#2D1820",
        "pos_weak":    "#172622",
    },
    "ash": {
        "bg":          "#11100E",
        "surface":     "#1A1816",
        "surface_2":   "#22201D",
        "border":      "#302D29",
        "border_2":    "#3D3934",
        "text":        "#F4F2F0",
        "text_2":      "#C0BCB6",
        "text_3":      "#87827B",
        "accent":      "#5DCAA5",
        "accent_weak": "#22352F",
        "pos":         "#5DCAA5",
        "neg":         "#F0997B",
        "warn":        "#EF9F27",
        "warn_weak":   "#2B200E",
        "neg_weak":    "#2B1A17",
        "pos_weak":    "#17271F",
    },
    "jade": {
        "bg":          "#0F1312",
        "surface":     "#1B1E1D",
        "surface_2":   "#1E2422",
        "border":      "#2A3330",
        "border_2":    "#36413D",
        "text":        "#F0F4F2",
        "text_2":      "#B4BEBA",
        "text_3":      "#7B8782",
        "accent":      "#5DCAA5",
        "accent_weak": "#1C3B34",
        "pos":         "#5DCAA5",
        "neg":         "#F0997B",
        "warn":        "#EF9F27",
        "warn_weak":   "#28200F",
        "neg_weak":    "#291B1B",
        "pos_weak":    "#152921",
    },
    "autumn": {
        "bg":          "#14100D",
        "surface":     "#1D1612",
        "surface_2":   "#281F1A",
        "border":      "#3A2D25",
        "border_2":    "#4C3A30",
        "text":        "#F7F2EE",
        "text_2":      "#C8BCB3",
        "text_3":      "#8D8075",
        "accent":      "#D97742",   # crisp burnt orange
        "accent_weak": "#331B0E",
        "pos":         "#5DCAA5",
        "neg":         "#F0997B",
        "warn":        "#EF9F27",
        "warn_weak":   "#2B1D0E",
        "neg_weak":    "#2B1814",
        "pos_weak":    "#15271E",
    },
    "winter": {
        "bg":          "#0C1017",
        "surface":     "#121822",
        "surface_2":   "#18202D",
        "border":      "#232E40",
        "border_2":    "#303E54",
        "text":        "#F0F4F8",
        "text_2":      "#B0BFCF",
        "text_3":      "#76869B",
        "accent":      "#70B6F6",   # icy pale blue
        "accent_weak": "#12283D",
        "pos":         "#5DCAA5",
        "neg":         "#F0997B",
        "warn":        "#EF9F27",
        "warn_weak":   "#271F10",
        "neg_weak":    "#281B20",
        "pos_weak":    "#132824",
    },
    "spring": {
        "bg":          "#0D130E",
        "surface":     "#141C15",
        "surface_2":   "#1A241B",
        "border":      "#273629",
        "border_2":    "#344737",
        "text":        "#F0F5F1",
        "text_2":      "#B2C2B5",
        "text_3":      "#788A7C",
        "accent":      "#48C774",   # fresh spring green
        "accent_weak": "#122E19",
        "pos":         "#48C774",
        "neg":         "#F0997B",
        "warn":        "#EF9F27",
        "warn_weak":   "#28200F",
        "neg_weak":    "#291B1B",
        "pos_weak":    "#132819",
    },
    "summer": {
        "bg":          "#14110A",
        "surface":     "#1D170D",
        "surface_2":   "#292013",
        "border":      "#3C2F1C",
        "border_2":    "#4F3E25",
        "text":        "#F7F4EB",
        "text_2":      "#C9C3AF",
        "text_3":      "#8F8870",
        "accent":      "#F2B33D",   # vivid warm golden amber
        "accent_weak": "#382708",
        "pos":         "#5DCAA5",
        "neg":         "#F0997B",
        "warn":        "#EF9F27",
        "warn_weak":   "#2B200E",
        "neg_weak":    "#2B1A17",
        "pos_weak":    "#16271D",
    },
}

DARK = DARK_VARIANTS["classic"]

LIGHT_VARIANTS = {
    "light": {
        "bg":          "#F8FAFC",   # crisp slate-50
        "surface":     "#FFFFFF",   # pure white
        "surface_2":   "#F1F5F9",   # slate-100
        "border":      "#E2E8F0",   # slate-200
        "border_2":    "#CBD5E1",   # slate-300
        "text":        "#0F172A",   # deep slate-900 (ultra-crisp high contrast)
        "text_2":      "#334155",   # slate-700
        "text_3":      "#64748B",   # slate-500
        "accent":      "#0D9488",   # vivid brand teal with WCAG AA contrast on white
        "accent_weak": "#CCFBF1",   # soft teal tint
        "pos":         "#16A34A",   # crisp green
        "neg":         "#DC2626",   # crisp coral red
        "warn":        "#B45309",   # amber (high-contrast WCAG AA)
        "warn_weak":   "#FEF3C7",   # amber tint
        "neg_weak":    "#FEE2E2",   # red tint
        "pos_weak":    "#DCFCE7",   # green tint
    },
    "light_warm": {
        "bg":          "#FBF9F5",   # warm paper
        "surface":     "#FFFFFF",   # white
        "surface_2":   "#F4EFE6",   # warm sand
        "border":      "#E6DFD5",   # sand border
        "border_2":    "#D4CAC0",   # deeper sand border
        "text":        "#1C1917",   # warm stone-900
        "text_2":      "#44403C",   # stone-700
        "text_3":      "#78716C",   # stone-500
        "accent":      "#0F766E",   # deep teal
        "accent_weak": "#D1FAE5",   # mint tint
        "pos":         "#15803D",   # green
        "neg":         "#B91C1C",   # red
        "warn":        "#B45309",   # amber
        "warn_weak":   "#FEF3C7",
        "neg_weak":    "#FEE2E2",
        "pos_weak":    "#DCFCE7",
    },
    "light_nordic": {
        "bg":          "#F0F4F8",   # cool nordic gray
        "surface":     "#FFFFFF",   # pure white
        "surface_2":   "#E2E8F0",   # cool ice-slate
        "border":      "#CBD5E1",   # slate border
        "border_2":    "#94A3B8",   # deeper border
        "text":        "#0B132B",   # deep navy
        "text_2":      "#1C2541",   # navy secondary
        "text_3":      "#475569",   # slate-600
        "accent":      "#0284C7",   # fjord blue
        "accent_weak": "#E0F2FE",   # sky tint
        "pos":         "#059669",   # emerald
        "neg":         "#E11D48",   # rose
        "warn":        "#B45309",   # amber (high-contrast WCAG AA)
        "warn_weak":   "#FEF3C7",
        "neg_weak":    "#FFE4E6",
        "pos_weak":    "#D1FAE5",
    },
}

LIGHT = LIGHT_VARIANTS["light"]
ALL_VARIANTS = {**DARK_VARIANTS, **LIGHT_VARIANTS}

DEFAULT_VARIANT = "classic"

# Ordered list of all available theme variants for UI pickers.
# Each entry: (session_key, display_label, swatch_hex)
VARIANT_LABELS = [
    # Dedicated light palettes
    ("light",         "Light (Clean)",     "#FFFFFF"),
    ("light_warm",    "Light (Warm)",      "#FBF9F5"),
    ("light_nordic",  "Light (Nordic)",    "#F0F4F8"),
    # Dark variants
    ("classic",       "Classic Dark",      "#1C1F25"),
    ("midnight",      "Midnight",          "#15161A"),
    ("void",          "Void",              "#1D212E"),
    ("graphite",      "Graphite",          "#1E1E1E"),
    ("plum",          "Plum",              "#252128"),
    ("ash",           "Ash",               "#22201D"),
    ("jade",          "Jade",              "#1E2422"),
    ("autumn",        "Autumn",            "#281F1A"),
    ("winter",        "Winter",            "#18202D"),
    ("spring",        "Spring",            "#1A241B"),
    ("summer",        "Summer",            "#292013"),
]


# =====================================================================
# Theme state
# =====================================================================
def init_theme():
    """Ensure a variant is set in session_state and configure chart templates."""
    if st is not None:
        if "ui_variant" not in st.session_state:
            # Respect legacy ui_theme if present
            if st.session_state.get("ui_theme") == "light":
                st.session_state.ui_variant = "light"
            else:
                st.session_state.ui_variant = DEFAULT_VARIANT
        # Ensure last_dark_variant is safely tracked for restoring dark palette selection
        last_d = st.session_state.get("last_dark_variant")
        if not last_d or last_d not in DARK_VARIANTS:
            curr = st.session_state.get("ui_variant", DEFAULT_VARIANT)
            st.session_state.last_dark_variant = curr if curr in DARK_VARIANTS else DEFAULT_VARIANT
        elif st.session_state.get("ui_variant") in DARK_VARIANTS:
            st.session_state.last_dark_variant = st.session_state["ui_variant"]
    apply_plotly_theme()


def is_dark_mode() -> bool:
    """Return True if the current active theme is dark, False for light."""
    v = current_theme_variant()
    return v not in LIGHT_VARIANTS and v != "light"


def current_theme_variant() -> str:
    if st is None:
        return DEFAULT_VARIANT
    v = st.session_state.get("ui_variant")
    if not v:
        v = "light" if st.session_state.get("ui_theme") == "light" else DEFAULT_VARIANT
    return v


def palette(theme: str = None) -> dict:
    if theme:
        if theme == "light":
            return LIGHT
        if theme == "dark":
            return DARK
        if theme in ALL_VARIANTS:
            return ALL_VARIANTS[theme]
    v = current_theme_variant()
    if v == "light":
        return LIGHT
    if v in ALL_VARIANTS:
        return ALL_VARIANTS[v]
    return DARK_VARIANTS["classic"]


def set_theme_mode(mode: str):
    """Explicitly switch to 'light' or 'dark' mode while preserving dark variant selection."""
    if st is None:
        return
    init_theme()
    curr = current_theme_variant()
    if mode == "light":
        if curr in DARK_VARIANTS:
            st.session_state.last_dark_variant = curr
        if curr not in LIGHT_VARIANTS:
            st.session_state.ui_variant = "light"
        st.session_state.ui_theme = "light"
    elif mode == "dark":
        target = st.session_state.get("last_dark_variant")
        if not target or target not in DARK_VARIANTS:
            target = DEFAULT_VARIANT
        st.session_state.ui_variant = target
        st.session_state.ui_theme = "dark"
    apply_plotly_theme()


def toggle_theme_mode():
    """Toggle between light mode and the previously selected dark variant."""
    if st is None:
        return
    init_theme()
    if is_dark_mode():
        set_theme_mode("light")
    else:
        set_theme_mode("dark")


def theme_toggle(sidebar: bool = True):
    """Render a compact Light/Dark toggle button."""
    if st is None:
        return
    init_theme()
    dark = is_dark_mode()
    label = "🌙  Dark Mode" if dark else "☀️  Light Mode"
    target = st.sidebar if sidebar else st
    if target.button(f"{label}  ·  Switch", width="stretch", key="ui_theme_toggle_btn"):
        toggle_theme_mode()
        st.rerun()


def apply_plotly_theme():
    """Configure default plotly template to match the active theme."""
    p = palette()
    try:
        import plotly.io as pio
        import plotly.graph_objects as go
        pio.templates["quest_theme"] = go.layout.Template(
            layout=go.Layout(
                plot_bgcolor="rgba(0,0,0,0)",
                paper_bgcolor="rgba(0,0,0,0)",
                font=dict(family="Inter", color=p["text_2"]),
                xaxis=dict(showgrid=False, zeroline=False, linecolor=p["border"], color=p["text_3"], tickfont=dict(color=p["text_3"])),
                yaxis=dict(showgrid=True, gridcolor=p["border"], zeroline=False, linecolor=p["border"], color=p["text_3"], tickfont=dict(color=p["text_3"])),
                colorway=[p["accent"], p["warn"], p["neg"], "#2563EB", p["text_3"], "#7C3AED", "#059669"],
                legend=dict(font=dict(color=p["text_2"])),
            )
        )
        pio.templates.default = "quest_theme"
    except Exception:
        pass


# =====================================================================
# CSS — tokens as variables + flat base overrides + motion
# =====================================================================
def css(theme: str = None) -> str:
    p = palette(theme)
    dark = is_dark_mode() if theme is None else (theme in DARK_VARIANTS or theme == "dark")
    color_scheme = "dark" if dark else "light"
    vars_block = "\n".join(f"        --q-{k.replace('_','-')}: {v};"
                           for k, v in p.items())
    return f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500&family=JetBrains+Mono:wght@400;500&display=swap');

    :root {{
        color-scheme: {color_scheme};
{vars_block}
        --q-radius: 12px;
        --q-radius-sm: 10px;
        --q-radius-lg: 16px;
        --q-gap: 12px;
        --q-ease: cubic-bezier(.22,.61,.36,1);
        --q-primary-btn-text: {'#0F1115' if dark else '#FFFFFF'};
        --q-card-shadow: {'none' if dark else '0 1px 3px rgba(0,0,0,0.05), 0 1px 2px rgba(0,0,0,0.03)'};
        --q-popover-shadow: {'0 8px 24px rgba(0,0,0,0.45)' if dark else '0 10px 25px -5px rgba(0,0,0,0.1), 0 8px 10px -6px rgba(0,0,0,0.06)'};
    }}

    /* ── Flatten the old gaming look ── */
    html, body {{ background: var(--q-bg) !important; }}
    .stApp {{ background: var(--q-bg) !important; color: var(--q-text);
              font-family: 'Inter', sans-serif; }}
    .stApp::before {{ display: none !important; }}   /* kill aurora */
    .block-container {{ max-width: 1200px; padding-top: 2.2rem;
        animation: q-page-in .38s var(--q-ease); }}
    @keyframes q-page-in {{ from {{ opacity: 0; transform: translateY(8px); }}
                            to {{ opacity: 1; transform: translateY(0); }} }}

    h1, h2, h3, h4 {{ color: var(--q-text); font-weight: 500;
                      letter-spacing: -0.2px; }}

    /* ── Sidebar ── */
    section[data-testid="stSidebar"] {{ background: var(--q-surface) !important;
        border-right: 1px solid var(--q-border); }}
    /* Force every Streamlit wrapper inside the sidebar to fill the full width.
       This is the chain: stSidebarContent → stVerticalBlock → stMarkdownContainer
       → stRadio → radiogroup → label. Every node must be 100% wide with no
       internal padding that would create an asymmetric right gap. */
    section[data-testid="stSidebar"] > div,
    section[data-testid="stSidebar"] [data-testid="stSidebarContent"],
    section[data-testid="stSidebar"] [data-testid="stVerticalBlock"],
    section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"],
    section[data-testid="stSidebar"] [data-testid="stRadio"],
    section[data-testid="stSidebar"] [data-testid="stWidgetLabel"],
    section[data-testid="stSidebar"] [data-testid="stElementContainer"] {{
        width: 100% !important; max-width: 100% !important;
        box-sizing: border-box !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stHorizontalBlock"] {{
        width: 100% !important; max-width: none !important; gap: 0 !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stHorizontalBlock"] > div {{
        padding-left: 0 !important; padding-right: 0 !important; min-width: 0 !important;
    }}
    button[data-testid="stSidebarCollapseButton"],
    button[kind="header"] {{
        visibility: hidden !important; width: 0 !important; min-width: 0 !important;
        height: 0 !important; padding: 0 !important; }}

    #quest-hamburger {{ position: fixed; top: 14px; left: 14px; z-index: 100000;
        width: 34px; height: 42px; display: flex; flex-direction: column;
        align-items: center; justify-content: center; gap: 4px; padding: 6px;
        border: 1px solid var(--q-border-2); border-radius: 9px;
        background: var(--q-surface); color: var(--q-accent); cursor: pointer; }}
    #quest-hamburger span {{ display: block; width: 3px; height: 19px;
        border-radius: 2px; background: currentColor; transition: height .15s var(--q-ease); }}
    #quest-hamburger:hover {{ background: var(--q-accent-weak); }}
    section[data-testid="stSidebar"] .stButton > button {{ min-height: 40px; }}

    /* ── Sidebar icon buttons (settings / bell) — real st.button() wrappers ── */
    /* The two icon buttons sit inside a horizontal block; strip all extra padding/margin
       so they share the same left/right edge as every other sidebar element. */
    .quest-icon-btn-row {{ width: 100%; display: flex; align-items: center;
        justify-content: space-between; gap: 8px; box-sizing: border-box; margin-bottom: 4px; }}
    .quest-icon-btn-row [data-testid="stElementContainer"],
    .quest-icon-btn-row [data-testid="stColumn"],
    .quest-icon-btn-row .stButton {{
        width: 100% !important; max-width: 100% !important; box-sizing: border-box !important;
        padding: 0 !important; margin: 0 !important; flex: 1 !important;
    }}
    /* Style the actual <button> element inside each icon wrapper */
    .quest-icon-btn-row .stButton > button {{
        width: 100% !important; height: 38px; min-height: 38px;
        padding: 0 !important; margin: 0 !important;
        background: var(--q-surface-2) !important;
        color: var(--q-text-2) !important;
        border: 1px solid var(--q-border-2) !important;
        border-radius: var(--q-radius-sm) !important;
        font-size: 1.05rem !important; display: flex; align-items: center;
        justify-content: center; box-sizing: border-box;
        transition: background .15s var(--q-ease), color .15s var(--q-ease); }}
    .quest-icon-btn-row .stButton > button:hover {{
        background: var(--q-accent-weak) !important; color: var(--q-accent) !important; }}
    /* Keep the old .quest-sidebar-icon class for any legacy HTML that still uses it */
    .quest-sidebar-icon-row {{ width: 100%; display: flex; align-items: center;
        justify-content: space-between; margin: 0; padding: 0; box-sizing: border-box; }}
    .quest-sidebar-icon {{ width: 38px; height: 38px; display: grid; place-items: center;
        color: var(--q-text-2); background: var(--q-surface-2); border: 1px solid var(--q-border-2);
        border-radius: var(--q-radius-sm); text-decoration: none; font-size: 1.05rem;
        box-sizing: border-box; transition: background .15s var(--q-ease), color .15s var(--q-ease); }}
    .quest-sidebar-icon:hover {{ background: var(--q-accent-weak); color: var(--q-accent); }}

    /* ── Nav radio: full-width card-style items ──
       The fix for the right-edge gap: both [role="radiogroup"] itself AND its
       parent stRadio wrapper must be explicitly 100% wide with box-sizing:border-box.
       Then each <label> child is also 100% wide — and all three together reach
       exactly the same right edge as the profile card and selectbox above them. */
    section[data-testid="stSidebar"] [role="radiogroup"],
    section[data-testid="stSidebar"] [data-testid="stRadioGroup"] {{
        gap: 8px !important;
        width: 100% !important;
        box-sizing: border-box !important;
        display: flex !important;
        flex-direction: column !important;
    }}
    section[data-testid="stSidebar"] [role="radiogroup"] > label,
    section[data-testid="stSidebar"] [role="radiogroup"] [data-testid="stRadioOption"],
    section[data-testid="stSidebar"] [data-testid="stRadioGroup"] [data-testid="stRadioOption"] {{
        width: 100% !important;
        box-sizing: border-box !important;
        padding: 10px 14px !important;
        border: 1px solid var(--q-border) !important;
        border-radius: var(--q-radius-sm) !important;
        cursor: pointer !important;
        background: var(--q-surface-2) !important;
        color: var(--q-text-2) !important;
        transition: background .15s var(--q-ease),
                    color .15s var(--q-ease),
                    border-color .15s var(--q-ease) !important;
        margin: 0 !important;
        display: flex !important;
        align-items: center !important;
    }}
    section[data-testid="stSidebar"] [role="radiogroup"] > label:hover,
    section[data-testid="stSidebar"] [data-testid="stRadioOption"]:hover {{
        background: var(--q-accent-weak) !important;
        color: var(--q-text) !important;
        border-color: var(--q-border-2) !important;
    }}
    section[data-testid="stSidebar"] [role="radiogroup"] > label:has(input:checked),
    section[data-testid="stSidebar"] [data-testid="stRadioOption"]:has(input:checked) {{
        background: var(--q-accent-weak) !important;
        color: var(--q-accent) !important;
        border-color: var(--q-accent) !important;
        font-weight: 500 !important;
    }}
    
    /* ── Completely hide all radio button circles / bullets across sidebar ── */
    section[data-testid="stSidebar"] [data-testid="stRadioOption"] [class*="etak9234"],
    section[data-testid="stSidebar"] [data-testid="stRadioOption"] [class*="etak9235"],
    section[data-testid="stSidebar"] [data-testid="stRadioGroup"] [class*="etak9234"],
    section[data-testid="stSidebar"] [data-testid="stRadioGroup"] [class*="etak9235"],
    section[data-testid="stSidebar"] [data-testid="stRadioOption"] div:has(+ [data-testid="stMarkdownContainer"]),
    section[data-testid="stSidebar"] [data-testid="stRadioOption"] span:has(+ [data-testid="stMarkdownContainer"]),
    section[data-testid="stSidebar"] [data-testid="stRadioOption"] > div > div > div:first-child:not([data-testid="stMarkdownContainer"]),
    section[data-testid="stSidebar"] [role="radiogroup"] label div:first-child:not(:has([data-testid="stMarkdownContainer"])):not([data-testid="stMarkdownContainer"]),
    section[data-testid="stSidebar"] [role="radiogroup"] [data-testid="stRadioOptionBullet"],
    section[data-testid="stSidebar"] [role="radiogroup"] input[type="radio"],
    section[data-testid="stSidebar"] [role="radiogroup"] input[type="radio"] ~ div,
    section[data-testid="stSidebar"] [role="radiogroup"] div[data-baseweb="radio"] > div:first-child,
    section[data-testid="stSidebar"] [role="radiogroup"] svg {{
        display: none !important;
        visibility: hidden !important;
        width: 0 !important;
        height: 0 !important;
        min-width: 0 !important;
        min-height: 0 !important;
        max-width: 0 !important;
        max-height: 0 !important;
        margin: 0 !important;
        padding: 0 !important;
        opacity: 0 !important;
        border: none !important;
        background: transparent !important;
        box-shadow: none !important;
        outline: none !important;
        pointer-events: none !important;
        position: absolute !important;
        left: -9999px !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stRadioOption"] [class*="etak9233"],
    section[data-testid="stSidebar"] [data-testid="stRadioOption"] > div > div {{
        gap: 0 !important;
        width: 100% !important;
        display: flex !important;
        align-items: center !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stRadioOption"] [data-testid="stMarkdownContainer"],
    section[data-testid="stSidebar"] [role="radiogroup"] [data-testid="stMarkdownContainer"] {{
        width: 100% !important;
        margin: 0 !important;
        padding: 0 !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stRadioOption"] [data-testid="stMarkdownContainer"] p,
    section[data-testid="stSidebar"] [role="radiogroup"] [data-testid="stMarkdownContainer"] p {{
        font-size: 0.95rem !important;
        font-weight: 500 !important;
        line-height: 1.4 !important;
        margin: 0 !important;
        padding: 0 !important;
    }}

    /* ── Buttons ── */
    .stButton > button {{
        background: var(--q-surface-2) !important;
        color: var(--q-text) !important;
        border: 1px solid var(--q-border-2) !important;
        border-radius: var(--q-radius-sm) !important;
        font-weight: 500 !important;
        transition: background .18s var(--q-ease), border-color .18s var(--q-ease), transform .12s var(--q-ease) !important;
    }}
    .stButton > button:hover {{
        background: var(--q-accent-weak) !important;
        border-color: var(--q-accent) !important;
        color: var(--q-text) !important;
    }}
    .stButton > button:active {{
        transform: scale(.98) !important;
    }}

    /* Streamlit widget labels can override the inherited theme colour. */
    .stApp [data-testid="stWidgetLabel"] p,
    .stApp [data-testid="stRadio"] [role="radiogroup"] [data-testid="stMarkdownContainer"] p,
    .stApp [data-testid="stRadioOption"] [data-testid="stMarkdownContainer"] p,
    .stApp [data-testid="stRadioOption"] [data-testid="stMarkdownContainer"] span {{
        color: var(--q-text) !important;
        -webkit-text-fill-color: var(--q-text) !important;
    }}
    .stApp [data-testid="stRadioOption"]:has(input:checked) [data-testid="stMarkdownContainer"] p,
    .stApp [data-testid="stRadioOption"]:has(input:checked) [data-testid="stMarkdownContainer"] span {{
        color: var(--q-accent) !important;
        -webkit-text-fill-color: var(--q-accent) !important;
    }}
    .stApp [data-testid="stSidebar"] [data-testid="stRadioOption"] [data-testid="stMarkdownContainer"] p {{
        color: var(--q-text) !important;
        -webkit-text-fill-color: var(--q-text) !important;
    }}
    .stApp input, .stApp textarea, .stApp select {{
        color: var(--q-text) !important;
        background-color: var(--q-surface) !important;
        border-color: var(--q-border-2) !important;
    }}
    .stApp input[type="radio"], .stApp input[type="checkbox"] {{
        accent-color: var(--q-accent) !important;
    }}
    .stApp button svg, .stApp [role="button"] svg {{
        color: currentColor !important; stroke: currentColor !important;
    }}

    /* ── Sidebar Buttons (Environment Switcher & Actions) ── */
    section[data-testid="stSidebar"] button,
    [data-testid="stSidebar"] button {{
        padding: 4px 6px !important;
        min-height: 32px !important;
        height: auto !important;
    }}
    section[data-testid="stSidebar"] button p,
    [data-testid="stSidebar"] button p,
    section[data-testid="stSidebar"] button div,
    [data-testid="stSidebar"] button div,
    section[data-testid="stSidebar"] button span,
    [data-testid="stSidebar"] button span {{
        white-space: nowrap !important;
        word-break: keep-all !important;
        text-overflow: ellipsis !important;
        font-size: 0.76rem !important;
        line-height: 1.2 !important;
    }}

    /* ── Tabs ── */
    .stTabs [data-baseweb="tab-list"] {{
        gap: 6px !important;
        border-bottom: 1px solid var(--q-border) !important;
        background: transparent !important;
    }}
    .stTabs [data-baseweb="tab"] {{
        color: var(--q-text-3) !important;
        font-weight: 500 !important;
        background: transparent !important;
        border-radius: 6px 6px 0 0 !important;
        padding: 8px 16px !important;
        transition: color .15s var(--q-ease) !important;
    }}
    .stTabs [data-baseweb="tab"]:hover {{
        color: var(--q-text) !important;
    }}
    .stTabs [aria-selected="true"] {{
        color: var(--q-text) !important;
        font-weight: 600 !important;
        border-bottom: 2px solid var(--q-accent) !important;
    }}
    .stTabs [data-baseweb="tab-highlight"] {{
        background-color: var(--q-accent) !important;
    }}

    /* ── Dataframe & Tables ── */
    div[data-testid="stDataFrame"] {{
        border: 1px solid var(--q-border) !important;
        border-radius: var(--q-radius) !important;
        overflow: hidden !important;
        background: var(--q-surface) !important;
        color-scheme: """ + color_scheme + f""" !important;
    }}
    div[data-testid="stDataFrame"] .dvn-scroller,
    div[data-testid="stDataFrame"] canvas {{
        background: var(--q-surface) !important;
    }}
    div[data-testid="stDataFrame"] [role="columnheader"] {{
        background: var(--q-surface-2) !important;
        color: var(--q-text) !important;
        font-weight: 600 !important;
        border-bottom: 1px solid var(--q-border) !important;
    }}
    div[data-testid="stDataFrame"] [role="gridcell"] {{
        background: var(--q-surface) !important;
        color: var(--q-text) !important;
    }}

    /* ── Native Table (st.table) ── */
    div[data-testid="stTable"],
    .stTable,
    table.stTable {{
        background: var(--q-surface) !important;
        color: var(--q-text) !important;
        border: 1px solid var(--q-border) !important;
        border-radius: var(--q-radius) !important;
        overflow: hidden !important;
    }}
    div[data-testid="stTable"] table,
    table.stTable {{
        width: 100% !important;
        border-collapse: collapse !important;
    }}
    div[data-testid="stTable"] thead tr,
    table.stTable thead tr {{
        background: var(--q-surface-2) !important;
        border-bottom: 1px solid var(--q-border) !important;
    }}
    div[data-testid="stTable"] th,
    table.stTable th {{
        color: var(--q-text) !important;
        font-weight: 600 !important;
        padding: 10px 14px !important;
        border-bottom: 1px solid var(--q-border) !important;
        font-size: 0.85rem !important;
        text-align: left !important;
    }}
    div[data-testid="stTable"] td,
    table.stTable td {{
        color: var(--q-text-2) !important;
        padding: 9px 14px !important;
        border-bottom: 1px solid var(--q-border) !important;
        font-size: 0.85rem !important;
    }}
    div[data-testid="stTable"] tbody tr:hover,
    table.stTable tbody tr:hover {{
        background: var(--q-accent-weak) !important;
    }}

    /* ── Header bar ── */
    header[data-testid="stHeader"] {{
        background: var(--q-bg) !important;
        border-bottom: 1px solid var(--q-border) !important;
    }}

    /* ── File uploader ── */
    div[data-testid="stFileUploader"] {{
        background: var(--q-surface-2) !important;
        border-radius: var(--q-radius-sm) !important;
    }}
    div[data-testid="stFileUploader"] section {{
        background: var(--q-surface-2) !important;
        color: var(--q-text) !important;
        border: 1px dashed var(--q-border-2) !important;
        border-radius: var(--q-radius-sm) !important;
    }}
    div[data-testid="stFileUploader"] label,
    div[data-testid="stFileUploader"] small,
    div[data-testid="stFileUploader"] span {{
        color: var(--q-text-2) !important;
    }}

    /* ── Primary buttons ── */
    .stButton > button[kind="primary"],
    button[data-testid="baseButton-primary"] {{
        background: var(--q-accent) !important;
        color: var(--q-primary-btn-text) !important;
        border: none !important;
        font-weight: 600 !important;
    }}
    .stButton > button[kind="primary"]:hover,
    button[data-testid="baseButton-primary"]:hover {{
        filter: brightness(1.08) !important;
        color: var(--q-primary-btn-text) !important;
    }}
    .stButton > button[kind="primary"] p,
    button[data-testid="baseButton-primary"] p,
    .stButton > button[kind="primary"] span,
    button[data-testid="baseButton-primary"] span {{
        color: var(--q-primary-btn-text) !important;
    }}

    /* ── Text area & text input ── */
    div[data-testid="stTextArea"] textarea,
    div[data-testid="stTextInput"] input,
    div[data-testid="stNumberInput"] input {{
        background: var(--q-surface) !important;
        color: var(--q-text) !important;
        border: 1px solid var(--q-border-2) !important;
        border-radius: var(--q-radius-sm) !important;
    }}
    div[data-testid="stTextArea"] textarea:focus,
    div[data-testid="stTextInput"] input:focus,
    div[data-testid="stNumberInput"] input:focus {{
        border-color: var(--q-accent) !important;
        box-shadow: 0 0 0 1px var(--q-accent) !important;
    }}
    div[data-testid="stTextArea"] textarea::placeholder,
    div[data-testid="stTextInput"] input::placeholder,
    div[data-testid="stNumberInput"] input::placeholder {{
        color: var(--q-text-3) !important;
        opacity: 1 !important;
    }}

    /* ── Multiselect & Selectbox ── */
    div[data-testid="stSelectbox"] div[data-baseweb="select"] > div,
    div[data-testid="stMultiSelect"] div[data-baseweb="select"] > div {{
        background: var(--q-surface) !important;
        color: var(--q-text) !important;
        border: 1px solid var(--q-border-2) !important;
        border-radius: var(--q-radius-sm) !important;
    }}
    div[data-testid="stSelectbox"] div[data-baseweb="select"] svg,
    div[data-testid="stMultiSelect"] div[data-baseweb="select"] svg {{
        color: var(--q-text-2) !important;
        fill: currentColor !important;
    }}
    div[data-testid="stMultiSelect"] span[data-baseweb="tag"] {{
        background: var(--q-accent-weak) !important;
        color: var(--q-text) !important;
        border: 1px solid var(--q-border) !important;
    }}
    div[data-testid="stMultiSelect"] span[data-baseweb="tag"] span {{
        color: var(--q-text) !important;
    }}

    /* ── Dropdown / popover menus ── */
    div[data-baseweb="popover"] {{
        background: var(--q-surface) !important;
        border: 1px solid var(--q-border) !important;
        border-radius: var(--q-radius-sm) !important;
        box-shadow: var(--q-popover-shadow) !important;
    }}
    ul[data-baseweb="menu"] {{
        background: var(--q-surface) !important;
        color: var(--q-text) !important;
        padding: 4px !important;
    }}
    li[data-baseweb="menu-item"] {{
        background: var(--q-surface) !important;
        color: var(--q-text) !important;
        border-radius: 6px !important;
    }}
    li[data-baseweb="menu-item"]:hover {{
        background: var(--q-accent-weak) !important;
        color: var(--q-text) !important;
    }}
    li[data-baseweb="menu-item"] div,
    li[data-baseweb="menu-item"] span,
    li[data-baseweb="menu-item"] p {{
        color: var(--q-text) !important;
    }}

    /* ── Expanders ── */
    div[data-testid="stExpander"] {{
        background: var(--q-surface) !important;
        border: 1px solid var(--q-border) !important;
        border-radius: var(--q-radius) !important;
        box-shadow: var(--q-card-shadow) !important;
    }}
    div[data-testid="stExpander"] summary {{
        color: var(--q-text) !important;
    }}
    div[data-testid="stExpander"] summary:hover {{
        color: var(--q-accent) !important;
    }}
    div[data-testid="stExpander"] summary svg {{
        color: var(--q-text-2) !important;
    }}
    div[data-testid="stExpander"] [data-testid="stExpanderDetails"] {{
        border-top: 1px solid var(--q-border) !important;
    }}

    /* ── Dialogs / Modals ── */
    div[data-testid="stDialog"] > div,
    div[data-testid="stModal"] > div {{
        background: var(--q-surface) !important;
        color: var(--q-text) !important;
        border: 1px solid var(--q-border) !important;
        border-radius: var(--q-radius-lg) !important;
        box-shadow: var(--q-popover-shadow) !important;
    }}
    div[data-testid="stDialog"] h2,
    div[data-testid="stModal"] h2 {{
        color: var(--q-text) !important;
    }}

    /* ── Dataframe cells & headers — force theme text/bg ── */
    div[data-testid="stDataFrame"] .dvn-scroller,
    div[data-testid="stDataFrame"] canvas {{
        background: var(--q-surface) !important;
    }}
    div[data-testid="stDataFrame"] [role="columnheader"],
    div[data-testid="stDataFrame"] [role="gridcell"] {{
        background: var(--q-surface) !important;
        color: var(--q-text) !important;
    }}

    /* ── Reusable component classes ── */
    .q-card {{ background: var(--q-surface); border: 1px solid var(--q-border);
        border-radius: var(--q-radius-lg); padding: 18px 20px;
        box-shadow: var(--q-card-shadow);
        transition: transform .16s var(--q-ease), border-color .16s var(--q-ease), box-shadow .16s var(--q-ease); }}
    .q-card:hover {{ transform: translateY(-2px); border-color: var(--q-border-2); box-shadow: 0 4px 14px rgba(0,0,0,0.08); }}
    .q-metric {{ background: var(--q-surface-2); border: 1px solid var(--q-border); border-radius: var(--q-radius);
        padding: 12px 14px; }}
    .q-metric .lbl {{ font-size: .72rem; color: var(--q-text-3);
        text-transform: uppercase; letter-spacing: .6px; }}
    .q-metric .val {{ font-size: 1.15rem; color: var(--q-text); font-weight: 500;
        font-family: 'JetBrains Mono', monospace; margin-top: 2px; }}
    .q-row {{ display: flex; justify-content: space-between; align-items: center;
        background: var(--q-surface-2); border: 1px solid var(--q-border); border-radius: var(--q-radius-sm);
        padding: 11px 13px; transition: transform .14s var(--q-ease),
        background .3s var(--q-ease); }}
    .q-row:hover {{ transform: translateY(-1px); background: var(--q-accent-weak); }}
    .q-mono {{ font-family: 'JetBrains Mono', monospace; }}
    .q-pos {{ color: var(--q-pos); }}
    .q-neg {{ color: var(--q-neg); }}
    .q-pill {{ display: inline-flex; align-items: center; gap: 5px;
        font-size: .72rem; padding: 3px 10px; border-radius: 999px; }}

    /* ── Legacy components (kept until their phase is restyled) ── */
    .dashboard-header {{ padding: 0 0 .5rem; margin-bottom: .5rem; }}
    .dashboard-header h1 {{ font-size: 2rem; font-weight: 500; margin: 0;
        color: var(--q-text); letter-spacing: -0.5px; }}
    .dashboard-header p {{ color: var(--q-text-3); margin: 2px 0 0;
        font-size: .9rem; }}
    .quest-profile-card {{ background: var(--q-surface-2);
        border: 1px solid var(--q-border); border-radius: var(--q-radius);
        padding: 12px 14px; display: flex; flex-direction: column; gap: 8px;
        position: relative; box-sizing: border-box; overflow: hidden; }}
    .quest-profile-header {{ display: flex; align-items: center; gap: 10px; width: 100%; min-width: 0;
        cursor: pointer; padding: 4px; margin: -4px; border-radius: 8px;
        transition: background 0.15s ease, transform 0.12s ease; }}
    .quest-profile-header:hover {{ background: var(--q-accent-weak); transform: translateY(-1px); }}
    .quest-profile-header:hover .quest-profile-name {{ color: var(--q-accent) !important; }}
    .quest-profile-header:active {{ transform: translateY(0px); }}
    @keyframes modalPop {{
        0% {{ transform: scale(0.92); opacity: 0; }}
        100% {{ transform: scale(1); opacity: 1; }}
    }}
    #quest-profile-modal-close-btn:hover {{
        background: rgba(255, 255, 255, 0.25) !important;
        transform: scale(1.08);
    }}
    .quest-profile-actions {{ position: absolute; top: 8px; left: 12px; right: 12px;
        display: flex; justify-content: space-between; color: var(--q-text-3); font-size: .9rem; }}
    .quest-profile-avatar {{ width: 38px; height: 38px; flex: 0 0 38px;
        display: grid; place-items: center; overflow: hidden; border-radius: 50%;
        background: var(--q-accent-weak); color: var(--q-accent); font-weight: 600; }}
    .quest-profile-avatar img {{ width: 100%; height: 100%; object-fit: cover; }}
    .quest-profile-copy {{ flex: 1 1 auto; min-width: 0; overflow: hidden; }}
    .quest-profile-label {{ font-size: .68rem; color: var(--q-text-3);
        text-transform: uppercase; letter-spacing: .6px; }}
    .quest-profile-name {{ font-size: .92rem; color: var(--q-text);
        font-weight: 600; margin-top: 0; white-space: nowrap !important;
        overflow: hidden !important; text-overflow: ellipsis !important;
        word-break: keep-all !important; line-height: 1.25; }}
    .quest-profile-user {{ font-size: .78rem; color: var(--q-accent);
        white-space: nowrap !important; overflow: hidden !important;
        text-overflow: ellipsis !important; word-break: keep-all !important; line-height: 1.2; }}
    .quest-profile-growth {{ display: flex; justify-content: space-between; align-items: center;
        width: 100%; padding-top: 6px; border-top: 1px solid var(--q-border); box-sizing: border-box; }}
    .quest-profile-growth-label {{ font-size: .65rem; color: var(--q-text-3);
        text-transform: uppercase; font-weight: 600; letter-spacing: 0.5px; }}
    .quest-profile-growth-val {{ font-size: .85rem; font-weight: 700;
        font-family: 'JetBrains Mono', monospace; white-space: nowrap !important; }}
    .quest-nav-label {{ color: var(--q-text-3); font-size: .7rem; text-transform: uppercase;
        letter-spacing: .08em; margin: 16px 0 8px; }}
    .quest-settings-sidebar-title {{ color: var(--q-text); font-size: 1.2rem;
        font-weight: 500; padding: 8px 0 18px; border-bottom: 1px solid var(--q-border); }}
    .q-settings-title {{ border-bottom: 1px solid var(--q-border); padding-bottom: 14px;
        margin-bottom: 18px; }}
    .q-settings-title span {{ display: block; color: var(--q-text); font-size: 1.8rem; font-weight: 500; }}
    .q-settings-title small, .q-settings-heading p {{ color: var(--q-text-3); }}
    .q-settings-heading {{ background: var(--q-surface); border: 1px solid var(--q-border);
        border-radius: var(--q-radius-lg); padding: 18px 20px 4px; margin-bottom: 0; }}
    .q-settings-heading h2 {{ margin: 0; font-size: 1.15rem; }}
    .q-settings-heading p {{ font-size: .82rem; margin-top: 5px; }}
    .q-avatar-large {{ width: 76px; height: 76px; object-fit: cover; border-radius: 50%;
        border: 2px solid var(--q-accent); margin: 4px 0 12px; }}
    .q-avatar-placeholder {{ display: grid; place-items: center; background: var(--q-accent-weak);
        color: var(--q-accent); font-size: 1.8rem; font-weight: 600; }}
    .q-settings-rail-title {{ color: var(--q-text-3); font-size: .68rem; letter-spacing: .12em;
        margin: 5px 0 10px; }}
    [data-testid="stVerticalBlock"]:has(.q-settings-rail-marker) [role="radiogroup"] {{ gap: 6px; }}
    [data-testid="stVerticalBlock"]:has(.q-settings-rail-marker) [role="radiogroup"] > label {{
        padding: 11px 12px; border-radius: var(--q-radius-sm); color: var(--q-text-2);
        cursor: pointer; transition: background .15s var(--q-ease), color .15s var(--q-ease); }}
    [data-testid="stVerticalBlock"]:has(.q-settings-rail-marker) [role="radiogroup"] > label:hover {{
        background: var(--q-surface-2); color: var(--q-text); }}
    [data-testid="stVerticalBlock"]:has(.q-settings-rail-marker) [role="radiogroup"] > label:has(input:checked) {{
        background: var(--q-surface-2); color: var(--q-text); font-weight: 500; }}
    [data-testid="stVerticalBlock"]:has(.q-settings-rail-marker) [role="radiogroup"] > label > div:first-child {{
        display: none !important; }}

    /* ── Motion ── */
    @keyframes q-fade {{ from {{ opacity: 0; transform: translateY(8px); }}
                         to {{ opacity: 1; transform: translateY(0); }} }}
    .q-enter {{ animation: q-fade .5s var(--q-ease) both; }}
    @keyframes q-shimmer {{ 0% {{ background-position: -400px 0; }}
                            100% {{ background-position: 400px 0; }} }}
    /* Allocation bars grow from 0 on load */
    @keyframes q-grow {{ from {{ width: 0 !important; }} }}
    .q-bar {{ animation: q-grow .9s var(--q-ease) both; }}
    /* Subtle pulse for the live-market pill */
    @keyframes q-pulse {{ 0%,100% {{ opacity: 1; }} 50% {{ opacity: .55; }} }}
    .q-live {{ animation: q-pulse 1.8s ease-in-out infinite; }}
    .q-skeleton {{ background: linear-gradient(90deg, var(--q-surface-2) 25%,
        var(--q-border) 37%, var(--q-surface-2) 63%);
        background-size: 800px 100%; animation: q-shimmer 1.4s infinite; }}

    /* ── Mobile Responsiveness ── */
    @media (max-width: 768px) {{
        /* Streamlit already slides the sidebar in as an overlay on small screens
           using its own transform. Do NOT override position/top/left here — doing
           so cancels that transform and renders the panel partly off-screen with
           the nav labels clipped. Only lift it above the hamburger. */
        section[data-testid="stSidebar"] {{
            z-index: 99999 !important;
        }}

        /* Main content: add top padding so content isn't behind hamburger */
        .block-container {{
            padding: 3.5rem 0.75rem 1.5rem !important;
            max-width: 100vw !important;
        }}

        /* Dashboard header */
        .dashboard-header h1 {{ font-size: 1.4rem !important; }}
        .dashboard-header p {{ font-size: 0.78rem !important; }}

        /* Cards & metrics */
        .q-card {{ padding: 12px 14px !important; }}
        .q-metric {{ padding: 10px 12px !important; }}
        .q-metric .val {{ font-size: 0.95rem !important; }}

        /* Portfolio value hero */
        #qv {{ font-size: 1.8rem !important; }}

        /* Stack ALL Streamlit columns vertically */
        div[data-testid="stHorizontalBlock"] {{
            flex-direction: column !important;
            gap: 10px !important;
        }}
        div[data-testid="stColumn"] {{
            width: 100% !important;
            flex: none !important;
            min-width: 100% !important;
        }}

        /* Tables scroll horizontally instead of overflowing */
        div[data-testid="stDataFrame"],
        div[data-testid="stTable"],
        .stTable {{
            overflow-x: auto !important;
            max-width: calc(100vw - 1.5rem) !important;
            display: block !important;
        }}

        /* Plotly charts stay within viewport */
        div[data-testid="stPlotlyChart"] {{
            max-width: 100% !important;
            overflow-x: auto !important;
        }}
        div[data-testid="stPlotlyChart"] > div {{
            max-width: 100% !important;
        }}

        /* Inputs full-width */
        div[data-testid="stTextInput"],
        div[data-testid="stSelectbox"],
        div[data-testid="stNumberInput"],
        div[data-testid="stMultiSelect"] {{
            width: 100% !important;
        }}

        /* Bigger touch targets on buttons */
        .stButton > button {{
            min-height: 48px !important;
            font-size: 0.97rem !important;
        }}
        section[data-testid="stSidebar"] .stButton > button {{
            min-height: 34px !important;
            padding: 4px 6px !important;
        }}

        /* Sidebar nav items bigger tap area */
        section[data-testid="stSidebar"] [role="radiogroup"] > label {{
            padding: 13px 12px !important;
        }}

        /* Profile card compact */
        .quest-profile-card {{
            padding: 10px 12px !important;
            gap: 6px !important;
        }}

        /* Expanders full width */
        .streamlit-expanderHeader {{
            font-size: 0.9rem !important;
        }}

        /* Plotly modebar shrink */
        .modebar {{ transform: scale(0.8); transform-origin: top right; }}

        /* q-row items line-wrap gracefully */
        .q-row {{
            flex-wrap: wrap !important;
            gap: 6px !important;
        }}
    }}

    /* ── Phone-specific (≤480px) ── */
    @media (max-width: 480px) {{
        .dashboard-header h1 {{ font-size: 1.2rem !important; }}
        .q-metric .val {{ font-size: 0.88rem !important; }}
        #qv {{ font-size: 1.5rem !important; }}
        .block-container {{ padding: 3.5rem 0.5rem 1rem !important; }}
        .q-card {{ padding: 10px 12px !important; border-radius: 10px !important; }}
        section[data-testid="stSidebar"] [role="radiogroup"] label p {{
            font-size: 0.88rem !important;
        }}
    }}

    @media (prefers-reduced-motion: reduce) {{
        .q-enter, .q-skeleton, .q-bar, .q-live, .block-container {{ animation: none !important; }}
        .q-row:hover, .q-card:hover {{ transform: none; }}
    }}
</style>
"""


# =====================================================================
# Component helpers (return HTML strings)
# =====================================================================
def metric_card(label: str, value: str, accent: str = None) -> str:
    color = f"color:var(--q-{accent});" if accent else ""
    return (f'<div class="q-metric"><div class="lbl">{label}</div>'
            f'<div class="val" style="{color}">{value}</div></div>')


def pill(text: str, tone: str = "accent", icon: str = "") -> str:
    """tone: accent | pos | neg | warn"""
    bg = {"accent": "var(--q-accent-weak)", "pos": "var(--q-pos-weak)",
          "neg": "var(--q-neg-weak)", "warn": "var(--q-warn-weak)"}.get(tone, "var(--q-accent-weak)")
    fg = f"var(--q-{ 'accent' if tone=='accent' else tone })"
    ic = f"{icon} " if icon else ""
    return f'<span class="q-pill" style="background:{bg};color:{fg};">{ic}{text}</span>'


def holding_row(name: str, sub: str, value: str, change: str,
                positive: bool = True) -> str:
    cls = "q-pos" if positive else "q-neg"
    return (
        f'<div class="q-row q-enter">'
        f'<div><div style="font-size:.82rem;font-weight:500;color:var(--q-text);">{name}</div>'
        f'<div style="font-size:.7rem;color:var(--q-text-3);">{sub}</div></div>'
        f'<div style="text-align:right;">'
        f'<div class="q-mono" style="font-size:.82rem;color:var(--q-text);">{value}</div>'
        f'<div class="q-mono {cls}" style="font-size:.7rem;">{change}</div></div>'
        f'</div>'
    )


def style_fig(fig):
    """Apply the active theme to any Plotly figure (in place). Returns fig."""
    p = palette()
    fig.update_layout(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Inter", color=p["text_2"]),
        colorway=[p["accent"], p["warn"], p["neg"], "#2563EB", p["text_3"], "#7C3AED", "#059669"],
        legend=dict(font=dict(color=p["text_2"])),
        hoverlabel=dict(bgcolor=p["surface"], font=dict(color=p["text"]),
                        bordercolor=p["border"]),
    )
    try:
        fig.update_xaxes(gridcolor=p["border"], zerolinecolor=p["border"],
                         linecolor=p["border"], color=p["text_3"],
                         tickfont=dict(color=p["text_3"]))
        fig.update_yaxes(gridcolor=p["border"], zerolinecolor=p["border"],
                         linecolor=p["border"], color=p["text_3"],
                         tickfont=dict(color=p["text_3"]))
    except Exception:
        pass  # figures without cartesian axes (pie, indicator)
    return fig


def value_hero(label: str, value: str, change: str, positive: bool = True) -> str:
    cls = "q-pos" if positive else "q-neg"
    return (
        f'<div style="margin-bottom:4px;">'
        f'<div style="font-size:.78rem;color:var(--q-text-3);">{label}</div>'
        f'<div class="q-mono" style="font-size:2.1rem;font-weight:500;color:var(--q-text);'
        f'letter-spacing:-1px;">{value}</div>'
        f'<div class="q-mono {cls}" style="font-size:.95rem;font-weight:500;">{change}</div>'
        f'</div>'
    )
