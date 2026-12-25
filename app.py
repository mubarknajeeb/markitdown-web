from __future__ import annotations

from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import streamlit as st
from markitdown import MarkItDown

from format_support import MAX_FILE_BYTES, convert_to_markdown, support_summary

st.set_page_config(
    page_title="محوّل الملفات إلى Markdown",
    page_icon="📄",
    layout="wide",
    initial_sidebar_state="collapsed",
)

MAX_TOTAL_SIZE = 50 * 1024 * 1024
MAX_FILES = 10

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
      <h1>محوّل الملفات إلى Markdown</h1>
      <p>ارفع المستندات والصور والأرشيفات والملفات النصية. تُحوّل الصيغ المدعومة إلى Markdown، ويُستخرج النص من الصور والصفحات المصوّرة باستخدام OCR عند توفره.</p>
    </div>
    """,
    unsafe_allow_html=True,
)

with st.expander("الصيغ التي يتعامل معها التطبيق", expanded=False):
    for category, formats in support_summary():
        st.markdown(f"**{category}:** {formats}")
    st.caption(
        "لا يمكن تحويل كل صيغة موجودة حرفيًا. الملفات المشفّرة مثل GPG تحتاج فك التشفير، "
        "وبعض الصيغ القديمة أو المتخصصة قد تتطلب برامج نظام غير متاحة على الاستضافة."
    )

with st.expander("حدود الاستخدام والخصوصية", expanded=False):
    st.write("حتى 10 ملفات في المرة الواحدة، بحد أقصى 25 ميجابايت للملف و50 ميجابايت لمجموع الرفع.")
    st.write("الأرشيفات لها حدود إضافية للحجم بعد فك الضغط وعدد الملفات ومستويات التداخل للحماية من الملفات الضارة.")
    st.write("OCR للصور وPDF يستخدم Tesseract المحلي على الخادم؛ لا يحتاج مفتاح API. قد تختلف الدقة حسب جودة الصورة واللغة والخط.")
    st.write("تفريغ الصوت إلى نص وتحليل محتوى الفيديو غير مفعّلين تلقائيًا. لا ترفع ملفات حساسة إلى استضافة عامة.")

uploaded_files = st.file_uploader(
    "اختر الملفات المراد تحويلها",
    type=None,
    accept_multiple_files=True,
    help="يمكن رفع أي امتداد؛ سيحاول التطبيق اختيار المحوّل المناسب، ويعرض سبب الرفض عند عدم توفر دعم للصيغة.",
)

if uploaded_files:
    total_size = sum(file.size for file in uploaded_files)
    st.caption(f"عدد الملفات: {len(uploaded_files)} · الحجم الإجمالي: {total_size / (1024 * 1024):.1f} MB")

    if len(uploaded_files) > MAX_FILES:
        st.error(f"الحد الأقصى هو {MAX_FILES} ملفات في المرة الواحدة.")
    elif any(file.size > MAX_FILE_BYTES for file in uploaded_files):
        st.error("يوجد ملف يتجاوز الحد الأقصى المسموح به (25 ميجابايت).")
    elif total_size > MAX_TOTAL_SIZE:
        st.error("مجموع أحجام الملفات يتجاوز 50 ميجابايت.")
    elif st.button("بدء التحويل", type="primary", use_container_width=True):
        converter = MarkItDown(enable_plugins=False)
        results: list[tuple[str, str, str]] = []
        failures: list[tuple[str, str]] = []

        progress = st.progress(0, text="جارٍ تجهيز الملفات...")
        for index, uploaded in enumerate(uploaded_files, start=1):
            filename = Path(uploaded.name).name
            try:
                markdown, method = convert_to_markdown(filename, uploaded.getvalue(), converter)
                if not markdown.strip():
                    raise ValueError("لم ينتج المحوّل نصًا من هذا الملف.")
                results.append((filename, markdown, method))
            except Exception as exc:
                message = str(exc).splitlines()[0][:240] or "تعذّر تحويل الملف."
                failures.append((filename, message))
            progress.progress(index / len(uploaded_files), text=f"تمت معالجة {index} من {len(uploaded_files)}")
        progress.empty()

        st.session_state["conversion_results"] = results
        st.session_state["conversion_failures"] = failures

if "conversion_results" in st.session_state:
    results = st.session_state["conversion_results"]
    failures = st.session_state.get("conversion_failures", [])

    if results:
        st.success(f"اكتمل استخراج المحتوى من {len(results)} ملف بنجاح.")
        if len(results) == 1:
            filename, markdown, method = results[0]
            output_name = f"{Path(filename).stem}.md"
            st.caption(f"طريقة المعالجة: {method}")
            st.subheader("معاينة النتيجة")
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
            st.subheader("الملفات المعالجة")
            for index, (filename, markdown, method) in enumerate(results):
                output_name = f"{Path(filename).stem}.md"
                with st.expander(f"📄 {output_name} — {method}"):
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
                for filename, markdown, _method in results:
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
    '<p class="muted" style="text-align:center;direction:rtl">يعتمد التطبيق على Microsoft MarkItDown وأدوات استخراج محلية. لا يضيف المشروع تخزينًا دائمًا للملفات المرفوعة.</p>',
    unsafe_allow_html=True,
)
