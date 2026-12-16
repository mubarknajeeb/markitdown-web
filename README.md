# MarkItDown Web

واجهة ويب عربية لتحويل المستندات إلى Markdown باستخدام مكتبة [Microsoft MarkItDown](https://github.com/microsoft/markitdown).

## التشغيل محليًا

يتطلب Python 3.10–3.14 (موصى به Python 3.12).

```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
source .venv/bin/activate

pip install -r requirements.txt
streamlit run app.py
```

## النشر

1. افتح [Streamlit Community Cloud](https://share.streamlit.io/).
2. اربط حساب GitHub.
3. اختر المستودع `mubarknajeeb/markitdown-web`.
4. اختر الفرع `main` والملف `app.py`.
5. اضغط Deploy.

## الصيغ المدعومة في النسخة الأولى

PDF, DOCX, PPTX, XLSX, XLS, HTML, CSV, JSON, XML, TXT, MD.

## حدود النسخة الأولى

- حتى 10 ملفات في الرفع الواحد.
- 25 MB لكل ملف، و50 MB إجماليًا.
- لا يوجد OCR للصفحات المصوّرة.
- لا يتم تفعيل MarkItDown plugins.
- لا نستخدم خدمات تحويل سحابية خارجية داخل التطبيق.

## تنبيه الخصوصية

المستندات المرفوعة تُعالج داخل جلسة التطبيق ولا تُحفظ في قاعدة بيانات أو تخزين دائم بواسطة هذا المشروع. استخدم ملفات لا تحتوي على معلومات شديدة الحساسية عند تجربة استضافة عامة، وراجع سياسة الخصوصية وحدود الاحتفاظ لدى مزود الاستضافة.

## التقنية

- Python 3.12
- Streamlit
- Microsoft MarkItDown
