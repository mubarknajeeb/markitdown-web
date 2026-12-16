from __future__ import annotations

from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import streamlit as st
from markitdown import MarkItDown

st.set_page_config(
    page_title="محوّل المستندات | MarkItDown",
    page_icon="📄",
    layout="wide",
    initial_sidebar_state="collapsed",
)

MAX_FILE_SIZE = 25 * 1024 * 1024
MAX_TOTAL_SIZE = 50 * 1024 * 1024
MAX_FILES = 10

SUPPORTED_EXTENSIONS = [
    "pdf", "docx", "pptx", "xlsx", "xls",
    "html", "htm", "csv", "json", "xml", "txt", "md",
]

st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+Arabic:wght@400;500;600;700&display=swap');
    html, body, [class*="css"] { font-family: 'IBM Plex Sans Arabic', sans-serif; }
    .block-container { max-width: 1100px; padding-top: 2rem; padding-bottom: 3rem; }
    .hero {
        padding: 1.6rem 1.8rem; border: 1px solid rgba(128,128,128,.25);
        border-radius: 18px; background: linear-gradient(135deg, rgba(80,100,130,.10), rgba(80,100,130,.025));
        margin-bottom: 1.4rem; direction: rtl; text-align: right;
    }
    .hero h1 { margin: 0 0 .45rem 0; font-size: 2rem; }
    .hero p { margin: 0; opacity: .78; line-height: 1.9; }
    .muted { opacity: .72; font-size: .9rem; }
    div[data-testid="stFileUploader"] { direction: rtl; }
    div[data-testid="stFileUploader"] section { border-radius: 14px; }
    .stDownloadButton button { width: 100%; }
    </style>
    """,
    unsafe_allow_html=True,
)

st.markdown(
    """
    <div class="hero">
      <h1>محوّل المستندات إلى Markdown</h1>
      <p>ارفع مستنداتك، حوّلها بمحرك Microsoft MarkItDown، ثم نزّل ملفات Markdown لتستخدمها مع ChatGPT أو Claude أو أي مساعد ذكاء اصطناعي.</p>
    </div>
    """,
    unsafe_allow_html=True,
)

with st.expander("أنواع الملفات المدعومة وحدود الاستخدام", expanded=False):
    st.write("PDF، Word (DOCX)، PowerPoint (PPTX)، Excel (XLSX وXLS)، HTML، CSV، JSON، XML، TXT وMarkdown.")
    st.write("حتى 10 ملفات في المرة الواحدة. الحد الأقصى 25 ميجابايت للملف و50 ميجابايت لمجموع الملفات.")
    st.caption("النسخة الأولى لا تنفّذ OCR للصفحات المصوّرة، ولا تستخدم خدمات ذكاء اصطناعي خارجية أثناء التحويل.")

uploaded_files = st.file_uploader(
    "اختر الملفات المراد تحويلها",
    type=SUPPORTED_EXTENSIONS,
    accept_multiple_files=True,
    help="يمكنك اختيار عدة ملفات من الهاتف أو الكمبيوتر.",
)

if uploaded_files:
    total_size = sum(file.size for file in uploaded_files)
    st.caption(f"عدد الملفات: {len(uploaded_files)} · الحجم الإجمالي: {total_size / (1024 * 1024):.1f} MB")

    if len(uploaded_files) > MAX_FILES:
        st.error(f"الحد الأقصى هو {MAX_FILES} ملفات في المرة الواحدة.")
    elif any(file.size > MAX_FILE_SIZE for file in uploaded_files):
        st.error("يوجد ملف يتجاوز الحد الأقصى المسموح به (25 ميجابايت).")
    elif total_size > MAX_TOTAL_SIZE:
        st.error("مجموع أحجام الملفات يتجاوز 50 ميجابايت.")
    elif st.button("بدء التحويل", type="primary", use_container_width=True):
        converter = MarkItDown(enable_plugins=False)
        results: list[tuple[str, str]] = []
        failures: list[tuple[str, str]] = []

        progress = st.progress(0, text="جارٍ تجهيز الملفات...")
        for index, uploaded in enumerate(uploaded_files, start=1):
            filename = Path(uploaded.name).name
            extension = Path(filename).suffix.lower().lstrip(".")
            try:
                uploaded.seek(0)
                converted = converter.convert_stream(
                    BytesIO(uploaded.getvalue()),
                    file_extension=extension,
                )
                markdown = converted.markdown or ""
                if not markdown.strip():
                    raise ValueError("لم ينتج المحوّل نصًا من هذا الملف.")
                results.append((filename, markdown))
            except Exception as exc:
                failures.append((filename, str(exc).splitlines()[0][:240] or "تعذّر تحويل الملف."))
            progress.progress(index / len(uploaded_files), text=f"تمت معالجة {index} من {len(uploaded_files)}")

        st.session_state["conversion_results"] = results
        st.session_state["conversion_failures"] = failures
        progress.empty()

if "conversion_results" in st.session_state:
    results = st.session_state["conversion_results"]
    failures = st.session_state.get("conversion_failures", [])

    if results:
        st.success(f"اكتمل تحويل {len(results)} ملف بنجاح.")
        if len(results) == 1:
            filename, markdown = results[0]
            output_name = f"{Path(filename).stem}.md"
            st.subheader("معاينة النتيجة")
            st.caption(output_name)
            st.text_area("محتوى Markdown", value=markdown, height=360, disabled=True, label_visibility="collapsed")
            st.download_button(
                "تنزيل ملف Markdown",
                data=markdown.encode("utf-8"),
                file_name=output_name,
                mime="text/markdown; charset=utf-8",
                type="primary",
                use_container_width=True,
            )
        else:
            st.subheader("الملفات المحوّلة")
            for index, (filename, markdown) in enumerate(results):
                output_name = f"{Path(filename).stem}.md"
                with st.expander(f"📄 {output_name}"):
                    st.text_area(
                        f"معاينة {output_name}",
                        value=markdown,
                        height=240,
                        disabled=True,
                        key=f"preview_{index}",
                    )
                    st.download_button(
                        f"تنزيل {output_name}",
                        data=markdown.encode("utf-8"),
                        file_name=output_name,
                        mime="text/markdown; charset=utf-8",
                        key=f"download_{index}",
                        use_container_width=True,
                    )

            archive_buffer = BytesIO()
            used_names: set[str] = set()
            with ZipFile(archive_buffer, "w", compression=ZIP_DEFLATED) as archive:
                for filename, markdown in results:
                    stem = Path(filename).stem
                    output_name = f"{stem}.md"
                    suffix = 2
                    while output_name in used_names:
                        output_name = f"{stem}_{suffix}.md"
                        suffix += 1
                    used_names.add(output_name)
                    archive.writestr(output_name, markdown.encode("utf-8"))
            st.download_button(
                "تنزيل جميع النتائج في ملف ZIP",
                data=archive_buffer.getvalue(),
                file_name="markdown-results.zip",
                mime="application/zip",
                type="primary",
                use_container_width=True,
            )

    if failures:
        st.warning(f"تعذّر تحويل {len(failures)} ملف.")
        for filename, reason in failures:
            st.write(f"**{filename}** — {reason}")

st.divider()
st.markdown(
    '<p class="muted" style="text-align:center;direction:rtl">يعمل هذا الموقع باستخدام Streamlit وMicrosoft MarkItDown. لا يضيف المشروع تخزينًا دائمًا للملفات المرفوعة.</p>',
    unsafe_allow_html=True,
)
