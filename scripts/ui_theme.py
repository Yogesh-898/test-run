"""Shared look for the pump app and its admin pages (dark industrial theme, red accent).
The colours below are also used by the plotly charts in pump_app.py."""

BG = "#17191D"
BG2 = "#252932"
RED = "#E2231A"
TXT = "#FFFFFF"
TXT2 = "#B8BBC2"
SILVER = "#A7ADB5"
BORDER = "#383D46"

# Curve colours follow the graph legend colour (this is how the impeller is identified).
CURVE_HEX = {
    "blue": "#3B8EEA", "red": "#E2231A", "green": "#8BC34A",
    "purple": "#A06CD5", "orange": "#F29A2E", "yellow": "#E8D44D",
}


def css():
    return f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap');
html, body, [class*="css"], .stApp {{ font-family: 'Inter', 'Segoe UI', system-ui, sans-serif; }}
.stApp {{ background: {BG}; color: {TXT}; }}
#MainMenu, footer, header[data-testid="stHeader"] {{ visibility: hidden; height: 0; }}
.block-container {{ padding: clamp(.8rem, 2vw, 1.6rem) clamp(.8rem, 3vw, 3rem) 3rem; max-width: min(1720px, 100%); }}

/* sidebar */
section[data-testid="stSidebar"] {{ background: {BG2}; border-right: 1px solid {BORDER}; }}
@media (min-width: 992px) {{ section[data-testid="stSidebar"] {{ min-width: 330px; }} }}
section[data-testid="stSidebar"] * {{ color: {TXT}; }}
/* reopen the minimised sidebar: the header is hidden, so its expand arrow is shown on its own, fixed in the top-left corner */
[data-testid="stExpandSidebarButton"], [data-testid="stSidebarCollapsedControl"], [data-testid="collapsedControl"] {{
    visibility: visible !important; opacity: 1 !important; }}
[data-testid="stExpandSidebarButton"], [data-testid="stSidebarCollapsedControl"] button, [data-testid="collapsedControl"] button {{
    position: fixed !important; top: 12px; left: 12px; z-index: 1000002; width: 44px; height: 44px;
    display: flex; align-items: center; justify-content: center; cursor: pointer;
    background: {RED} !important; border: 1px solid {RED} !important; border-radius: 3px; box-shadow: 0 2px 10px rgba(0,0,0,.5); }}
[data-testid="stExpandSidebarButton"]:hover, [data-testid="stSidebarCollapsedControl"] button:hover, [data-testid="collapsedControl"] button:hover {{
    background: #F0372E !important; border-color: #F0372E !important; }}
[data-testid="stExpandSidebarButton"] *, [data-testid="stSidebarCollapsedControl"] button *, [data-testid="collapsedControl"] button * {{
    visibility: visible !important; color: {TXT} !important; fill: {TXT} !important; font-size: 1.7rem !important; }}
[data-testid="stSidebarCollapseButton"] button, [data-testid="stSidebarCollapseButton"] {{ opacity: 1 !important; visibility: visible !important; }}
[data-testid="stSidebarCollapseButton"] button {{ background: {BG} !important; border: 1px solid {RED} !important; border-radius: 3px; }}
[data-testid="stSidebarCollapseButton"] button * {{ color: {RED} !important; fill: {RED} !important; }}
.side-title {{ font-size: .72rem; letter-spacing: .16em; text-transform: uppercase; color: {SILVER}; margin: .2rem 0 .8rem; }}

/* inputs */
label, .stMarkdown p {{ color: {TXT2}; }}
div[data-baseweb="input"], div[data-baseweb="select"] > div, .stNumberInput input {{
    background: {BG} !important; border-color: {BORDER} !important; color: {TXT} !important; border-radius: 3px !important; }}
div[data-baseweb="input"]:focus-within, div[data-baseweb="select"] > div:focus-within {{ border-color: {RED} !important; }}
div[data-baseweb="tag"] {{ background: {BORDER} !important; }}
.stNumberInput button {{ background: {BG2} !important; border-color: {BORDER} !important; color: {SILVER} !important; }}

/* buttons */
.stButton > button, div[data-testid="stFormSubmitButton"] > button {{
    background: {RED}; color: {TXT}; border: 1px solid {RED}; border-radius: 3px;
    font-weight: 600; letter-spacing: .08em; text-transform: uppercase; padding: .6rem 1rem; width: 100%; }}
.stButton > button:hover, div[data-testid="stFormSubmitButton"] > button:hover {{ background: #F0372E; border-color: #F0372E; color: {TXT}; }}

/* header */
.topbar {{ display: flex; flex-wrap: wrap; align-items: center; gap: 12px 16px; padding: clamp(10px, 1.6vw, 14px) clamp(12px, 2vw, 20px); background: {BG2};
    border: 1px solid {BORDER}; border-left: 4px solid {RED}; border-radius: 3px; margin-bottom: 22px; }}
.topbar .mark {{ flex: none; width: 34px; height: 34px; background: {RED}; clip-path: polygon(0 0, 100% 0, 100% 62%, 62% 100%, 0 100%); }}
.topbar h1 {{ font-size: clamp(1rem, 1.6vw, 1.35rem); font-weight: 600; letter-spacing: .04em; margin: 0; color: {TXT}; }}
.topbar .sub {{ color: {SILVER}; font-size: clamp(.62rem, 1vw, .78rem); letter-spacing: .12em; text-transform: uppercase; margin-top: 2px; }}
.topbar .chip {{ margin-left: auto; font-family: 'JetBrains Mono', monospace; font-size: .74rem; color: {SILVER};
    border: 1px solid {BORDER}; padding: 5px 10px; border-radius: 3px; background: {BG}; }}

/* panels & tiles */
.sec {{ font-size: .72rem; letter-spacing: .16em; text-transform: uppercase; color: {SILVER}; margin: 26px 0 10px;
    padding-bottom: 6px; border-bottom: 1px solid {BORDER}; }}
.hero {{ background: {BG2}; border: 1px solid {BORDER}; border-top: 3px solid {RED}; border-radius: 3px; padding: clamp(12px, 2vw, 18px) clamp(14px, 2.2vw, 22px); }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(clamp(150px, 20vw, 240px), 1fr)); gap: 12px; margin: 14px 0; }}
.tile .adj {{ color:#ff6b6b; font-size:11px; margin-top:4px; }}
.grid .tile.wide {{ grid-column: 1 / -1; }}
.hero .k {{ color: {SILVER}; font-size: .72rem; letter-spacing: .14em; text-transform: uppercase; }}
.hero .model {{ font-size: clamp(1.4rem, 3.2vw, 2.3rem); word-break: break-word; font-weight: 700; letter-spacing: .02em; line-height: 1.15; margin: 2px 0 4px; }}
.hero .meta {{ color: {TXT2}; font-size: .9rem; }}
.tile {{ background: {BG2}; border: 1px solid {BORDER}; border-radius: 3px; padding: 14px 16px; height: 100%; }}
.tile .k {{ color: {SILVER}; font-size: .68rem; letter-spacing: .14em; text-transform: uppercase; margin-bottom: 6px; }}
.tile .v {{ font-family: 'JetBrains Mono', monospace; font-size: clamp(1.15rem, 2vw, 1.6rem); overflow-wrap: anywhere; font-weight: 500; color: {TXT}; line-height: 1.1; }}
.tile .u {{ font-size: .8rem; color: {TXT2}; margin-left: 4px; font-family: 'Inter', sans-serif; }}
.tile .s {{ color: {TXT2}; font-size: .76rem; margin-top: 6px; }}
.tile .s::first-letter {{ text-transform: uppercase; }}
.tile.accent {{ border-color: {RED}; }}
.tile.accent .v {{ color: {RED}; }}
.sw {{ display:inline-block; width:11px; height:11px; border-radius:2px; margin-right:7px; vertical-align:-1px; border:1px solid {BORDER}; }}

.nofit {{ background: {BG2}; border: 1px solid {RED}; border-left: 4px solid {RED}; border-radius: 3px; padding: 18px 22px; }}
.nofit .t {{ color: {RED}; font-size: clamp(1.2rem, 2.4vw, 1.6rem); font-weight: 700; letter-spacing: .12em; }}
.note {{ background: {BG2}; border: 1px solid {BORDER}; border-left: 3px solid {SILVER}; border-radius: 3px;
    padding: 9px 14px; margin: 6px 0; color: {TXT2}; font-size: .86rem; }}
.empty {{ background: {BG2}; border: 1px dashed {BORDER}; border-radius: 3px; padding: 26px; text-align: center; color: {TXT2}; }}

/* tables / expanders / tabs */
div[data-testid="stExpander"] {{ background: {BG2}; border: 1px solid {BORDER}; border-radius: 3px; }}
div[data-testid="stExpander"] summary {{ color: {TXT}; }}
div[data-testid="stDataFrame"] {{ border: 1px solid {BORDER}; border-radius: 3px; }}
button[data-baseweb="tab"] {{ color: {TXT2}; }}
button[data-baseweb="tab"][aria-selected="true"] {{ color: {TXT}; }}
div[data-baseweb="tab-highlight"] {{ background: {RED} !important; }}
div[data-baseweb="tab-border"] {{ background: {BORDER} !important; }}
hr {{ border-color: {BORDER}; }}
@media (max-width: 640px) {{
  .topbar .chip {{ margin-left: 0; }}
  .grid {{ grid-template-columns: repeat(2, 1fr); gap: 8px; }}
  .tile {{ padding: 10px 12px; }}
  .tile .s {{ font-size: .7rem; }}
  .sec {{ margin-top: 20px; }}
}}
@media (max-width: 380px) {{ .grid {{ grid-template-columns: 1fr; }} }}
@media (min-width: 2000px) {{ html {{ font-size: 18px; }} }}
</style>
"""


def inject_css(st):
    st.markdown(css(), unsafe_allow_html=True)
