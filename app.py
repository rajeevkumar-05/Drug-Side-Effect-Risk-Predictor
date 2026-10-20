"""Medicine Explorer: a fast, transparent successor to the original predictor."""
from datetime import datetime, timezone
from html import escape
from pathlib import Path
import logging
import sqlite3
import time
import streamlit as st
from medicine_explorer.catalog import Catalog, ingredients, shared_ingredients
from medicine_explorer.config import Settings
from medicine_explorer.reports import json_report, text_report

st.set_page_config(page_title="Medicine Explorer", page_icon="✚", layout="wide")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

st.markdown("""<style>
:root { --ink: #142d40; --teal: #087f8c; }
.block-container { max-width: 1260px; padding-top: 4.25rem; padding-bottom: 3rem; }
[data-testid="stSidebar"] { background: #fff; border-right: 1px solid #e5ebf1; }
[data-testid="stSidebar"] .block-container { padding-top: 2rem; }
h1,h2,h3 { letter-spacing: -.035em; }
.brand {font-size: 23px; font-weight: 800; color: #142d40; letter-spacing: -.7px; margin-bottom: 4px;}
.brand b { color: #087f8c; }
.eyebrow {font-size: 11px; font-weight: 800; color: #087f8c; letter-spacing: 2px; text-transform: uppercase; margin: 8px 0 16px;}
.hero {background: linear-gradient(120deg,#e4f3f1,#edf2fb); border: 1px solid #dceae9; padding: 34px 38px; border-radius: 22px; margin-bottom: 24px; position: relative; overflow: hidden;}
.hero h1 {color:#142d40; font-size: clamp(32px,4vw,48px); line-height: 1.12; padding: 0; max-width: 720px; font-weight: 800; margin: 0 0 16px;}
.hero h1 span { color: #087f8c; }
.hero p {color:#506679; max-width: 670px; font-size: 16px; line-height: 1.7; margin:0;}
.pill {display:inline-block; font-size:11px; font-weight:700; padding:5px 10px; border-radius:20px; color:#087f8c; background:#e6f4f1; margin:4px 4px 8px 0;}
.muted {color:#667b8d; font-size:13px; line-height:1.6;}
.card-title {font-size:17px; line-height:1.35; font-weight:750; margin:8px 0 8px; color:#142d40;}
.record-label {font-size:11px; letter-spacing:1px; font-weight:750; color:#758698; text-transform:uppercase;}
.note {background:#fff7e8; border-left:3px solid #e1a23c; border-radius:6px; padding:14px 18px; color:#6c542b; font-size:13px; line-height:1.65; margin:14px 0;}
.sidebar-note {background:#f2f7fa; border-radius:12px; padding:16px; margin-top:18px;}
.footer {color:#7a8a98; font-size:12px; border-top:1px solid #e0e7ef; padding-top:20px; margin-top:32px;}
[data-testid="stMetric"] {background:#fff; border:1px solid #e4ebf2; border-radius:14px; padding:16px 20px;}
[data-testid="stMetricLabel"] {font-size:12px; color:#667b8d;}
[data-testid="stMetricValue"] {font-size:27px; color:#142d40;}
[data-testid="stVerticalBlockBorderWrapper"] {border-radius:16px;}
.stButton>button, .stDownloadButton>button {border-radius:9px; font-weight:650;}
@media(max-width:640px){.hero{padding:24px;}.block-container{padding-top:4.25rem;}}
</style>""", unsafe_allow_html=True)


@st.cache_resource(show_spinner=False)
def catalog_service(data_path, runtime_dir, source_path, modified):
    service = Catalog(Settings(Path(data_path), Path(runtime_dir), Path(source_path)))
    service.ensure_ready()
    return service


@st.cache_resource(show_spinner=False)
def account_service(runtime_dir):
    from medicine_explorer.accounts import Accounts
    settings = Settings.from_env()
    return Accounts(Settings(settings.data_path, Path(runtime_dir), settings.source_path))


@st.cache_resource(show_spinner=False)
def label_service(runtime_dir):
    from medicine_explorer.labels import LabelClient
    settings = Settings.from_env()
    return LabelClient(Settings(settings.data_path, Path(runtime_dir), settings.source_path))


settings = Settings.from_env()
for key, value in {"route": "Explore", "query": "", "search_input": "", "page_offset": 0,
                   "compare_ids": [], "selected_id": None, "user": None, "initialized": False}.items():
    if key not in st.session_state:
        st.session_state[key] = value
if not st.session_state.initialized:
    candidate = st.query_params.get("medicine")
    if candidate and len(candidate) == 24:
        st.session_state.selected_id = candidate
    st.session_state.initialized = True


def flash(message, kind="info"):
    st.session_state.flash = (message, kind)


def go(route):
    st.session_state.route = route


def logout():
    for key in list(st.session_state):
        del st.session_state[key]
    st.session_state.route = "Explore"
    st.query_params.clear()


def current_user():
    user = st.session_state.get("user")
    if user and not account_service(str(settings.runtime_dir)).valid_session(user):
        # Do not mutate a navigation widget after it has been instantiated.
        st.session_state.user = None
        flash("Your sign-in session expired. Sign in again to use your saved library.")
        return None
    return user


def open_record(record_id):
    st.session_state.selected_id = record_id
    st.session_state.route = "Explore"
    st.query_params["medicine"] = record_id
    user = current_user()
    if user:
        account_service(str(settings.runtime_dir)).remember(user["id"], record_id)


def close_record():
    st.session_state.selected_id = None
    st.query_params.clear()


def set_search(query):
    st.session_state.search_input = query
    st.session_state.query = query
    st.session_state.page_offset = 0
    st.session_state.route = "Explore"
    st.session_state.manufacturer_filter = "All manufacturers"
    close_record()


def add_comparison(record_id):
    selected = list(st.session_state.compare_ids)
    if record_id in selected:
        flash("That record is already in your comparison.")
    elif len(selected) >= 3:
        flash("Compare up to three records. Remove one to add another.", "warning")
    else:
        st.session_state.compare_ids = [*selected, record_id]
        flash("Added to comparison. Open Compare in the sidebar.", "success")


def remove_comparison(record_id):
    st.session_state.compare_ids = [x for x in st.session_state.compare_ids if x != record_id]


def save_record(record_id, remove=False):
    user = current_user()
    if user:
        service = account_service(str(settings.runtime_dir))
        (service.remove if remove else service.save)(user["id"], record_id)
        flash("Removed from saved medicines." if remove else "Saved to your medicine library.", "success")


def product_label(record):
    return f"{record['name']} · {record['composition']} · {record['manufacturer']} · {record['id'][-5:]}"


user = current_user()
with st.sidebar:
    st.markdown('<div class="brand"><b>✚</b> Medicine Explorer</div>', unsafe_allow_html=True)
    st.caption("A clearer view of your medicine.")
    st.divider()
    st.radio("WORKSPACE", ["Explore", "Voice & image", "Compare", "Saved medicines", "Data & sources", "Account"], key="route")
    if st.session_state.compare_ids:
        st.button(f"Compare selected ({len(st.session_state.compare_ids)}/3)", on_click=go, args=("Compare",), width="stretch")
    st.divider()
    if user:
        st.caption("SIGNED IN AS")
        st.write(user["username"])
        st.button("Sign out", on_click=logout, width="stretch")
    else:
        st.caption("You're exploring as a guest.")
        st.button("Sign in / create account", on_click=go, args=("Account",), width="stretch")
    st.markdown('<div class="sidebar-note"><div class="record-label">Designed for clarity</div><p class="muted">Read the recorded information. Confirm the exact medicine. See where the data came from.</p></div>', unsafe_allow_html=True)
    st.caption("Educational project · Version 2.0")

if "flash" in st.session_state:
    message, kind = st.session_state.pop("flash")
    getattr(st, kind)(message)


def get_catalog():
    try:
        stamp = settings.data_path.stat().st_mtime_ns
        return catalog_service(str(settings.data_path), str(settings.runtime_dir), str(settings.source_path), stamp)
    except (OSError, ValueError, sqlite3.Error):
        logging.exception("Catalogue initialization failed")
        st.error("The medicine catalogue is unavailable. Check the configured CSV and writable data folder, then restart.")
        st.stop()


def render_downloads(records, metadata, key):
    c1, c2 = st.columns(2)
    c1.download_button("Download text report", text_report(records, metadata), "medicine-report.txt", "text/plain", key=key + "_txt", width="stretch")
    c2.download_button("Download data (JSON)", json_report(records, metadata), "medicine-report.json", "application/json", key=key + "_json", width="stretch")


def render_official_reference(record):
    from medicine_explorer.labels import LabelError
    st.markdown("#### Check a US label reference")
    st.caption("DailyMed is a separate US source. Results may refer to a different brand, strength, route, or formulation. Searching does not verify equivalence to this catalogue record.")
    default = ingredients(record["composition"])
    default_query = default[0] if default else record["name"]
    with st.form("label_search_" + record["id"]):
        query = st.text_input("Ingredient or US medicine name", value=default_query[:120], max_chars=120)
        force = st.checkbox("Refresh from source instead of using today's cached result")
        submitted = st.form_submit_button("Find DailyMed references", type="primary")
    state_key = "label_result_" + record["id"]
    if submitted:
        try:
            with st.spinner("Checking DailyMed…"):
                result = label_service(str(settings.runtime_dir)).search(query, force=force)
                st.session_state[state_key] = {"query": query, **result}
        except LabelError as exc:
            st.session_state.pop(state_key, None)
            st.warning(str(exc))
    result = st.session_state.get(state_key)
    if not result:
        return
    if result["stale"]:
        st.warning("The source is unavailable. Showing a previously cached response. " + result["error"])
    st.caption(f"Reference search: {result['query']} · Retrieved {result['fetched_at'][:19]} UTC · " + ("Cached response" if result["cached"] else "Fetched from DailyMed"))
    if not result["data"]:
        st.info("No DailyMed candidates were returned. This does not mean the medicine has no side effects. Try the active ingredient's US name.")
        return
    options = {r["setid"]: r for r in result["data"]}
    chosen = st.selectbox("Choose a candidate reference to inspect", list(options), index=None,
                          placeholder="Check product identity before opening", format_func=lambda x: options[x]["title"],
                          key="label_choice_" + record["id"])
    if not chosen:
        return
    candidate = options[chosen]
    st.caption("DailyMed publication date: " + candidate["published_date"])
    st.link_button("Open complete original label ↗", candidate["url"])
    if st.button("Read label sections", key="read_label_" + record["id"]):
        try:
            with st.spinner("Loading label sections…"):
                st.session_state["label_preview_" + chosen] = label_service(str(settings.runtime_dir)).label(chosen, force=force)
        except LabelError as exc:
            st.warning(str(exc))
    preview = st.session_state.get("label_preview_" + chosen)
    if preview:
        st.info("This is an excerpt of the selected US label. Read the complete source for tables, footnotes, and context. It has not been verified as the same product as your catalogue selection.")
        if preview["stale"]:
            st.warning("Cached label: the source could not be refreshed.")
        st.caption(f"Retrieved {preview['fetched_at'][:19]} UTC · Label effective date as supplied: {preview['data']['label_effective_date'] or 'Not supplied'}")
        if not preview["data"]["sections"]:
            st.info("No supported sections could be extracted. Open the complete original label.")
        for index, section in enumerate(preview["data"]["sections"]):
            with st.expander(section["title"], expanded=index == 0):
                st.text(section["text"])
                if section["truncated"]:
                    st.caption("Preview shortened. Open the complete label above.")


def render_detail(record, catalog):
    source = catalog.metadata()["source"]
    st.button("← Back to results", on_click=close_record)
    st.markdown('<div class="eyebrow">Medicine record</div>', unsafe_allow_html=True)
    st.title(record["name"])
    st.caption(record["manufacturer"] + " · Record " + record["id"][-8:])
    st.info("Confirm the name, ingredients, and strength on your package before using this information.")
    left, right = st.columns([1.65, 1], gap="large")
    with left:
        with st.container(border=True):
            st.markdown("#### Composition")
            st.write(record["composition"])
            parts = ingredients(record["composition"])
            if len(parts) > 1:
                st.caption(f"{len(parts)} ingredient names detected from the written composition. This is not an interaction check.")
            st.divider()
            st.markdown("#### Uses recorded in the catalogue")
            st.write(record["uses"] or "Not recorded.")
        with st.container(border=True):
            st.markdown("#### Reported side effects")
            st.write(record["side_effects"] or "No side-effect text is recorded. This does not establish absence of side effects.")
            st.caption("Original catalogue wording. The source does not reliably separate individual effects or provide their frequency or severity. This may be incomplete or outdated.")
    with right:
        with st.container(border=True):
            st.markdown("#### Your workspace")
            user = current_user()
            if user:
                saved = record["id"] in account_service(str(settings.runtime_dir)).saved_ids(user["id"])
                st.button("Remove from saved" if saved else "Save medicine", key="detail_save", on_click=save_record,
                          args=(record["id"], saved), width="stretch", type="primary")
            else:
                st.button("Sign in to save", on_click=go, args=("Account",), width="stretch", type="primary")
            st.button("Add to comparison", key="detail_compare", on_click=add_comparison, args=(record["id"],),
                      disabled=record["id"] in st.session_state.compare_ids, width="stretch")
            st.caption("This record has its own link in your browser's address bar.")
            st.divider()
            st.markdown("#### Data transparency")
            st.caption("Source: " + source.get("name", "Local catalogue") + "\n\nSource publication date: " + str(source.get("source_updated_at") or "Unknown") + "\n\nPersonal risk estimate: unavailable")
        if st.toggle("Show catalogue package photo", key="photo_" + record["id"]):
            from urllib.parse import urlparse
            url = urlparse(record["image_url"])
            if url.scheme == "https" and url.hostname in {"onemg.gumlet.io", "onemg.gumlet.com"}:
                st.image(record["image_url"], caption="Catalogue photo; appearance may vary.", width="stretch")
            else:
                st.caption("A supported package photo is unavailable.")
    tabs = st.tabs(["Reports", "US label references", "Review data"])
    with tabs[0]:
        render_downloads([record], catalog.metadata(), "detail_report")
    with tabs[1]:
        render_official_reference(record)
    with tabs[2]:
        st.caption("These percentages came with the CSV. Review counts and collection methods are unknown. They do not measure safety, treatment effectiveness, or adverse-effect probability.")
        columns = st.columns(3)
        for column, (label, value) in zip(columns, record["reviews"].items()):
            column.metric(label + " reviews", f"{value:g}%" if value is not None else "Unknown")


def render_card(record, prefix):
    with st.container(border=True):
        st.markdown('<div class="record-label">Catalogue record</div><div class="card-title">' + escape(record["name"]) + '</div>', unsafe_allow_html=True)
        st.caption(record["manufacturer"])
        st.write(record["composition"][:145] + ("…" if len(record["composition"]) > 145 else ""))
        st.caption(" ".join(record["uses"].split())[:100] + ("…" if len(record["uses"]) > 100 else ""))
        a, b = st.columns([1.4, 1])
        a.button("View details", key=prefix + "_open_" + record["id"], on_click=open_record,
                 args=(record["id"],), width="stretch", type="primary")
        b.button("Compare +", key=prefix + "_compare_" + record["id"], on_click=add_comparison,
                 args=(record["id"],), disabled=record["id"] in st.session_state.compare_ids, width="stretch")
        st.caption("Record " + record["id"][-8:])


def render_explore():
    catalog = get_catalog()
    if st.session_state.selected_id:
        record = catalog.get(st.session_state.selected_id)
        if record:
            render_detail(record, catalog)
            return
        st.warning("That record is not in the current catalogue. Search for the product again.")
        close_record()
    st.markdown('<div class="hero"><div class="eyebrow">Medicine information, made clearer</div><h1>Know your medicine.<br><span>Understand the details.</span></h1><p>Explore ingredients, recorded uses, and side effects. Compare medicine records and keep useful information close at hand.</p></div>', unsafe_allow_html=True)
    metadata = catalog.metadata()
    columns = st.columns(3)
    columns[0].metric("Medicine records", f"{metadata['records']:,}")
    columns[1].metric("Manufacturers", f"{metadata['manufacturers']:,}")
    columns[2].metric("Search mode", "Local & indexed")
    st.write("")
    with st.form("catalogue_search"):
        a, b = st.columns([2.4, 1])
        a.text_input("Search by medicine, ingredient, or manufacturer", key="search_input", max_chars=200,
                     placeholder="Try paracetamol, Augmentin, or metformin")
        manufacturer = b.selectbox("Manufacturer", ["All manufacturers", *catalog.manufacturers()], key="manufacturer_filter")
        submitted = st.form_submit_button("Search catalogue", type="primary", width="stretch")
    if submitted:
        st.session_state.query = st.session_state.search_input.strip()
        st.session_state.page_offset = 0
        close_record()
    if not st.session_state.query:
        st.caption("QUICK START")
        buttons = st.columns(4)
        for column, query in zip(buttons, ["Paracetamol", "Amoxycillin", "Metformin", "Cetirizine"]):
            column.button(query, on_click=set_search, args=(query,), width="stretch")
    chosen_manufacturer = "" if manufacturer == "All manufacturers" else manufacturer
    started = time.perf_counter()
    result = catalog.search(st.session_state.query, chosen_manufacturer, offset=st.session_state.page_offset)
    elapsed_ms = (time.perf_counter() - started) * 1000
    if result["offset"] >= result["total"] and result["offset"] > 0:
        st.session_state.page_offset = 0
        result = catalog.search(st.session_state.query, chosen_manufacturer)
    st.markdown("### " + ("Search results" if st.session_state.query else "Explore the catalogue"))
    st.caption(f"{result['total']:,} matching records · Local query {elapsed_ms:.1f} ms · Choose the exact strength and formulation.")
    if not result["items"]:
        st.info("No matching records. Try a shorter name or active ingredient, or remove the manufacturer filter.")
        suggestions = catalog.suggestions(st.session_state.query, chosen_manufacturer)
        if suggestions:
            st.markdown("#### Similar names to check")
            st.caption("Spelling suggestions only. They may be different medicines.")
            for index, name in enumerate(suggestions):
                st.button(name, key=f"suggestion_{index}", on_click=set_search, args=(name,))
    else:
        for start in range(0, len(result["items"]), 3):
            for column, record in zip(st.columns(3, gap="medium"), result["items"][start:start + 3]):
                with column:
                    render_card(record, "search")
        a, b, c = st.columns([1, 2, 1])
        a.button("← Previous", disabled=result["offset"] == 0, on_click=lambda: st.session_state.update(page_offset=max(0, st.session_state.page_offset - 12)), width="stretch")
        b.caption(f"Page {result['offset'] // 12 + 1} of {max(1, (result['total'] + 11) // 12)}")
        c.button("Next →", disabled=result["offset"] + 12 >= result["total"], on_click=lambda: st.session_state.update(page_offset=st.session_state.page_offset + 12), width="stretch")
    st.markdown('<div class="note">The catalogue’s original publication date is unknown. Recorded side effects are information to review, not a prediction of what will happen to you.</div>', unsafe_allow_html=True)


def render_capture():
    st.markdown('<div class="eyebrow">Find the right record</div>', unsafe_allow_html=True)
    st.title("Speak a name. Read a package.")
    st.write("Use the printed medicine name or active ingredient to start a search. You choose the matching record.")
    voice, photo = st.tabs(["Voice search", "Package text"])
    with voice:
        st.info("Voice recognition depends on browser support and microphone permission. Your browser may send speech to its recognition provider. You can always type instead.")
        from st_voice_component import voice_component
        data = voice_component()
        transcript = str(data.get("transcript", ""))[:200]
        if transcript:
            st.write("Heard: " + transcript)
        if not data.get("supported", True):
            st.warning("Voice recognition is unavailable in this browser. Try a supported browser or type the name.")
        # New transcripts update an editable field before that widget is instantiated.
        if transcript and data.get("is_final") and transcript != st.session_state.get("last_transcript"):
            st.session_state.voice_query = transcript
            st.session_state.last_transcript = transcript
        st.text_input("Check or edit the spoken name", key="voice_query", max_chars=200)
        st.button("Search this name", key="voice_search", type="primary", disabled=not st.session_state.get("voice_query", "").strip(),
                  on_click=lambda: set_search(st.session_state.get("voice_query", "").strip()))
    with photo:
        from medicine_explorer.ocr import availability, extract_text, OCRError
        st.caption("A clear photo of printed package text works best. This does not identify loose pills by colour or shape.")
        available = availability()
        if not available:
            st.info("An offline image-reading engine isn't available in this deployment. Paste or type the medicine name below to search.")
            with st.expander("Enable automatic package text reading"):
                st.write("Windows uses its built-in OCR language support automatically. On other platforms, install the optional OCR dependencies and Tesseract program. Restart once Tesseract is on PATH, or set TESSERACT_CMD to its executable.")
                st.code("python -m pip install -r requirements-ocr.txt", language="powershell")
        else:
            st.caption("Offline text recognition is ready. Photos are processed by this app without an external OCR service; temporary image copies are deleted after recognition.")
        def reset_package():
            st.session_state.package_text = ""
            st.session_state.package_query = ""
        upload = st.file_uploader("Package photo (PNG or JPG, up to 8 MB)", type=["png", "jpg", "jpeg"],
                                 key="package_upload", on_change=reset_package)
        if upload:
            if upload.size > 8 * 1024 * 1024:
                st.error("Choose an image smaller than 8 MB.")
            elif st.button("Read package text", disabled=not available, type="primary"):
                try:
                    with st.spinner("Reading printed text…"):
                        st.session_state.package_text = extract_text(upload)
                        st.session_state.package_query = st.session_state.package_text.splitlines()[0][:200]
                except OCRError as exc:
                    st.warning(str(exc))
        st.text_area("Package text — paste or correct it here", key="package_text", height=140, max_chars=5000)
        st.text_input("Check the medicine or ingredient name to search", key="package_query", max_chars=200,
                      help="Pick the printed product or ingredient name from the text above.")
        st.button("Find catalogue matches", key="package_search", disabled=not st.session_state.get("package_query", "").strip(),
                  on_click=lambda: set_search(st.session_state.get("package_query", "").strip()), type="primary")


def render_compare():
    st.markdown('<div class="eyebrow">Side by side</div>', unsafe_allow_html=True)
    st.title("Compare medicine records")
    st.write("Look at ingredients, strengths, uses, and recorded side effects for up to three records.")
    catalog = get_catalog()
    with st.form("compare_find"):
        query = st.text_input("Find a record to add", max_chars=200, placeholder="Medicine or ingredient name")
        find = st.form_submit_button("Find records")
    if find:
        st.session_state.compare_query = query
    if st.session_state.get("compare_query"):
        result = catalog.search(st.session_state.compare_query, limit=20)
        if result["items"]:
            choices = {r["id"]: r for r in result["items"]}
            chosen = st.selectbox("Choose the exact record", list(choices), format_func=lambda x: product_label(choices[x]), index=None,
                                  placeholder="Choose strength and manufacturer", key="compare_candidate")
            st.button("Add selected record", on_click=add_comparison, args=(chosen,), disabled=not chosen or len(st.session_state.compare_ids) >= 3)
        else:
            st.info("No matching records.")
    records = [r for ident in st.session_state.compare_ids if (r := catalog.get(ident))]
    if not records:
        st.info("Your comparison is empty. Search above, or add records from Explore.")
        return
    st.markdown('<div class="note">This comparison does not decide which medicine is safer, recommend a substitute, or check drug interactions.</div>', unsafe_allow_html=True)
    for column, record in zip(st.columns(len(records)), records):
        with column, st.container(border=True):
            st.markdown('<div class="card-title">' + escape(record["name"]) + '</div>', unsafe_allow_html=True)
            st.caption(record["manufacturer"])
            for title, field in [("Composition", "composition"), ("Recorded uses", "uses"), ("Recorded side effects", "side_effects")]:
                st.markdown("**" + title + "**")
                st.write(record[field] or "Not recorded.")
                st.divider()
            st.button("Remove", key="remove_compare_" + record["id"], on_click=remove_comparison, args=(record["id"],), width="stretch")
    shared = shared_ingredients(records)
    if shared:
        st.warning("Ingredient-name overlap: " + ", ".join(shared) + ". This is a text-based overlap check, not proof of an interaction or dosing problem. Do not change treatment based on it.")
    else:
        st.caption("No exact ingredient-name overlap was detected. Spelling variants may be missed; this does not establish compatibility.")
    render_downloads(records, catalog.metadata(), "compare_report")


def render_library():
    st.markdown('<div class="eyebrow">Your workspace</div>', unsafe_allow_html=True)
    st.title("Saved medicines")
    user = current_user()
    if not user:
        st.info("Sign in to save records and keep a private viewing history. Catalogue search is available without an account.")
        st.button("Open account", on_click=go, args=("Account",), type="primary")
        return
    catalog = get_catalog()
    service = account_service(str(settings.runtime_dir))
    for tab, mode, ids in zip(st.tabs(["Saved records", "Recent history"]), ["saved", "history"],
                             [service.saved_ids(user["id"]), service.history_ids(user["id"])]):
        with tab:
            if not ids:
                st.info("Nothing here yet. Open a medicine record to get started.")
            # Limit page rendering even if a user has a large library.
            total_pages = max(1, (len(ids) + 11) // 12)
            page = st.number_input("Page", min_value=1, max_value=total_pages, value=1, key="library_page_" + mode)
            for ident in ids[(page - 1) * 12:page * 12]:
                record = catalog.get(ident)
                if not record:
                    st.caption("An older saved record is no longer in this catalogue: " + ident)
                    if mode == "saved":
                        st.button("Remove unavailable record", key="remove_unavailable_" + ident, on_click=save_record, args=(ident, True))
                    continue
                with st.container(border=True):
                    st.markdown("**" + record["name"] + "**")
                    st.caption(record["composition"] + " · " + record["manufacturer"])
                    a, b = st.columns([1, 1])
                    a.button("Open record", key=mode + "_open_" + ident, on_click=open_record, args=(ident,))
                    if mode == "saved":
                        b.button("Remove saved record", key="unsave_" + ident, on_click=save_record, args=(ident, True))
            if mode == "history" and ids:
                st.button("Clear viewing history", on_click=lambda: service.clear_history(user["id"]))


def render_sources():
    st.markdown('<div class="eyebrow">Know the limits</div>', unsafe_allow_html=True)
    st.title("Data & sources")
    catalog = get_catalog()
    metadata = catalog.metadata()
    a, b, c = st.columns(3)
    a.metric("Original CSV rows", f"{metadata['source_rows']:,}")
    b.metric("Exact duplicates removed", metadata["exact_duplicates_removed"])
    c.metric("Searchable records", f"{metadata['records']:,}")
    st.markdown("### Local catalogue")
    st.write(metadata["source"].get("description", "Original project catalogue."))
    source = metadata["source"]
    if not source.get("source_url") or not source.get("source_updated_at") or source.get("license") in (None, "Not established"):
        st.warning("The original dataset URL, license, or publication date has not been established. Treat this as an educational catalogue, not a current clinical reference.")
    else:
        from urllib.parse import urlparse
        if urlparse(source["source_url"]).scheme == "https":
            st.link_button("Original dataset source ↗", source["source_url"])
        st.caption(f"Source publication date: {source['source_updated_at']} · License: {source['license']}")
    for item in metadata["source"].get("limitations", []):
        st.write("• " + item)
    st.caption(f"Local import: {metadata['imported_at'][:19]} UTC. This is an import time, not the source's publication date.")
    st.caption("Catalogue fingerprint: " + metadata["sha256"][:16])
    st.markdown("### Optional US label references")
    st.write("On a medicine detail page, you can search DailyMed for a separate label reference. The app caches successful responses for 24 hours, supports manual refresh, and identifies stale cached results if the source is unavailable. There is no automatic mapping from an Indian brand to a US label.")
    st.link_button("DailyMed web services ↗", "https://dailymed.nlm.nih.gov/dailymed/app-support-web-services.cfm")
    st.markdown("### What this app can explain")
    st.write("It retrieves recorded medicine information, helps you find and compare exact records, and shows the limits of each source. It does not calculate personal medical risk, prescribe treatment, infer clinical severity, or guarantee a complete list of side effects.")
    with st.expander("Project architecture"):
        st.write("The interface, indexed catalogue, account storage, label client, and reports are separate modules. A read-only API can serve other clients. Heavy ML libraries are optional and are never loaded to search the catalogue.")
        st.code("python -m uvicorn medicine_explorer.api:app --host 127.0.0.1 --port 8000", language="powershell")
        st.caption("SQLite supports the local demo and a single persistent server. Multiple independent application servers require shared storage or a database-service migration; this version does not claim distributed account storage.")


def render_account():
    from medicine_explorer.accounts import AccountError
    st.markdown('<div class="eyebrow">Keep useful records close</div>', unsafe_allow_html=True)
    st.title("Your account")
    st.write("Save medicine records and revisit your history. You can explore the catalogue without signing in.")
    service = account_service(str(settings.runtime_dir))
    user = current_user()
    if user:
        st.success("Signed in as " + user["username"])
        st.caption("Sessions expire after one hour. Accounts and saved records live in this deployment's private data folder.")
        st.button("Open my saved medicines", on_click=go, args=("Saved medicines",), type="primary")
        with st.expander("Delete my account and saved information"):
            with st.form("delete_account", clear_on_submit=True):
                password = st.text_input("Current password", type="password", max_chars=200)
                confirm = st.checkbox("Delete my account, saved records, and viewing history permanently")
                delete = st.form_submit_button("Delete my account")
            if delete:
                if not confirm:
                    st.warning("Select the confirmation to delete this account.")
                else:
                    try:
                        service.delete_account(user["id"], password)
                        logout()
                        flash("Your account and saved information were deleted.", "success")
                        st.rerun()
                    except AccountError as exc:
                        st.error(str(exc))
        return
    login, signup = st.tabs(["Sign in", "Create account"])
    with login:
        with st.form("login", clear_on_submit=True):
            username = st.text_input("Username", max_chars=32, key="login_username")
            password = st.text_input("Password", type="password", max_chars=200, key="login_password")
            submit = st.form_submit_button("Sign in", type="primary", width="stretch")
        if submit:
            if not username.strip() or not password:
                st.warning("Enter both your username and password.")
            else:
                try:
                    st.session_state.user = service.login(username, password)
                    flash("Signed in. Your saved medicines are ready.", "success")
                    st.rerun()
                except AccountError as exc:
                    st.error(str(exc))
    with signup:
        with st.form("signup", clear_on_submit=True):
            username = st.text_input("Choose username", max_chars=32, help="3–32 letters, numbers, dots, underscores, or hyphens.", key="signup_username")
            password = st.text_input("Choose password", type="password", max_chars=200, help="At least 10 characters and at most 72 UTF-8 bytes.", key="signup_password")
            confirm = st.text_input("Repeat password", type="password", max_chars=200, key="signup_confirm")
            create = st.form_submit_button("Create account", type="primary", width="stretch")
        if create:
            if password != confirm:
                st.error("The passwords don't match.")
            else:
                try:
                    service.register(username, password)
                    st.success("Account created. Open the Sign in tab and enter your new details.")
                except AccountError as exc:
                    st.error(str(exc))
    st.caption("Usernames are case-insensitive. Passwords are hashed, not stored as readable text. Five recent sign-in attempts per username trigger a temporary limit.")


routes = {"Explore": render_explore, "Voice & image": render_capture, "Compare": render_compare,
          "Saved medicines": render_library, "Data & sources": render_sources, "Account": render_account}
try:
    routes[st.session_state.route]()
except sqlite3.Error:
    logging.exception("Storage operation failed")
    st.error("The data store is temporarily unavailable. Please try again shortly.")
st.markdown('<div class="footer">Medicine Explorer · Educational information, with visible limits. For treatment decisions, speak to a qualified healthcare professional.</div>', unsafe_allow_html=True)
