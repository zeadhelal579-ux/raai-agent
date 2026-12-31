

## راعي · backend

يرجع الاستيراد رقم دفعة. يحلل العامل الملفات، ويقترح تغييرات تحتاج مراجعة. يسترجع البحث مقتطفات SQLite FTS5 من النسخة المعتمدة ثم يرسل الأدلة للنموذج.

نقطة الدخول `raai/api.py`. راجع [تفاصيل الإعداد والاختبار](../docs/architecture/backend.md) و[الإصدارات والاعتماديات](../docs/TOOLS.md). من [مجلد التشغيل](..) استخدم `PYTHONPATH="$PWD/backend" uv run --python 3.13 --with-requirements requirements.lock --no-project python -m pytest -q` بعد إعداد المتطلبات. افحص حالة الدفعة، وعند فشل التحليل تأكد أن عملية Python الفرعية ترى حزمة raai.
