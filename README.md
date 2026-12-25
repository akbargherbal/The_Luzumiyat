# The_Luzumiyat

تحويل كتاب **شرح لزوم ما لا يلزم** لأبي العلاء المعري (الجزء الأول، طبعة دار المعارف، تحقيق إبراهيم الإبياري ومحمد إبراهيم سليم) من نسخة PDF **ممسوحة ضوئيًا** إلى بيانات JSON منظمة وقابلة للمراجعة البشرية.

> المصدر الوحيد المعتمد في خط الإنتاج هو **نماذج NVIDIA المتاحة عبر Free Endpoint** (`integrate.api.nvidia.com`). لا تُستخدم أي مزودات أخرى.
> المصدر: `luzoom.pdf` — 412 صفحة صور (لا يحتوي PDF على طبقة نصية).

## حالة خدمة NVIDIA — عطل مؤقت (مهم)

> **⏸️ إيقاف مؤقت (2026-12-25):** تقرر إيقاف الـ VM مؤقتًا بانتظار عودة خدمة صور NVIDIA. كل الملفات والحالة مدفوعة إلى GitHub، والقرارات موثقة في [`docs/DECISIONS.md`](docs/DECISIONS.md) مع قائمة الاستئناف. لا توجد أي صفحات محتوى مستخرجة بعد (19 placeholder فقط).

- منذ **19 ديسمبر 2026** تعاني خدمة NVIDIA المجانية للمدخلات البصرية من عطل: **كل طلب يحتوي صورة (أو فيديو) يرجع `HTTP 503`** برسالة `content safety screening is temporarily unavailable`، بينما الطلبات النصية تعمل.
- أكد فريق NVIDIA في [منتدى المطورين](https://forums.developer.nvidia.com/t/all-vision-models-return-503-content-safety-screening-is-temporarily-unavailable-text-works/393346) أن المشكلة معروفة وأن الفريق يعمل عليها، دون موعد محدد للإصلاح (تزامنًا مع العطل).
- ينطبق العطل على `integrate.api.nvidia.com` وعلى [build.nvidia.com](https://build.nvidia.com) وعلى عدة نماذج في آن واحد (Qwen4، Nemotron 3.5 Super VL، Nemotron 3 Nano Omni، Inkling...)، مهما كان حجم الصورة أو مصدرها. تفاصيل المراجع في [`docs/MODELS.md`](docs/MODELS.md).
- نقطة NVIDIA المنفصلة `nemotron-3.5-parse` (تحليل مستندات) جرّبت أيضًا ولم تستجب خلال المهلة (حتى الطلب الناقص)، فهي ليست بديلًا حاليًا.
- **الأثر على المشروع:** لم يبدأ استخراج المحتوى بعد؛ المنجز حاليًا هو 19 صفحة `placeholder` + كامل خط الأنابيب (كودًا واختبارات جافة) + خريطة الصفحات + المخطط. لا تُستهلك أي حصة أو رصيد لأن الطلبات ترفض فورًا.
- **المراقبة والاستئناف التلقائي:**
  ```bash
  python scripts/probe_nvidia.py --once
  python scripts/probe_nvidia.py --loop --interval 180 --max-minutes 600 --benchmark-on-recovery
  ```
  عند عودة الخدمة يبدأ `benchmark` تلقائيًا على صفحة العينة، ثم نختار النماذج ونبدأ الاستخراج بدفعات 20 صفحة مع الدفع إلى GitHub.

## بنية الكتاب (خريطة الصفحات)

| صفحات PDF | المحتوى | ملاحظات |
|---|---|---|
| 1–10 | الغلاف، لاصقة مكتبة، صفحات فارغة، صفحة العنوان، صفحة العنوان النصفية، ختم/علامات مكتبة | `placeholder` (بلا OCR) |
| 11–17 | مقدمة المحقق (مرقّمة بالحروف: أ–ز) | `مقدمة_المحقق` |
| 18 | فارغة | `placeholder` |
| 19–66 | مقدمة أبي العلاء (الطبعة ص 5–52) | `مقدمة_المؤلف` |
| 67–397 | **اللزوميات** (الطبعة ص 53–383) | `لزومية` — 331 صفحة |
| 398 | فارغة | `placeholder` |
| 399–404 | فهرس القصائد للجزء الأول | `فهرس` |
| 405–407 | فارغة | `placeholder` |
| 408 | صفحة إعلان الناشر (دار المعارف) | `نشرة_ناشر` |
| 409–410 | فارغة | `placeholder` |
| 411 | بطاقة/جيب مكتبة | `placeholder` |
| 412 | الغلاف الخلفي | `placeholder` |

- العلاقة بين ترقيم PDF وترقيم المطبوع: **صفحة PDF = الصفحة المطبوعة + 14** (من PDF 19 إلى 404).
- صفحات `placeholder` لا يُستخرج نصها؛ يُحفظ رقم صفحة PDF (وتصنيفها) فقط لأغراض الترقيم والمراجعة.

## المخطط (Schema)

- `schema/page.schema.json`: مخطط كل صفحة (`data/pages/page_XXXX.json`).
- الصفحات الشعرية تتبع مخطط العينة `sample/ground_truth.json` (المفاتيح: `رقم_الصفحة`, `العنوان`, `الأبيات` → `رقم_البيت`, `البيت`, `الشرح_اللغوي`, `الشاهد_الشعري`, `المعنى`) مع حقول إضافية اختيارية للاستكمال عبر الصفحات (`استكمال_من_السابقة`, `يتبع`, `أقسام`, `مدخل`, `خاتمة`).
  - الشرح المشترك لعدة أبيات يُوضع على أول بيت مع `يشمل_الأبيات: [...]`، ولا يُكرر على بقية أبيات المجموعة.
  - استكمال شرح الصفحة السابقة يُوضع في `استكمال_من_السابقة`.
- الصفحات النثرية: `رقم_الصفحة`, `نوع_الصفحة`, `النص`, واختياريًا `العنوان`, `الحواشي`.
- كل صفحة تُثرى بعد الاستخراج بـ `رقم_صفحة_PDF`, `نوع_الصفحة`، وحالة الاستخراج والمراجعة في `data/state.json`.

## هيكل المستودع

```
config/pages.json        خريطة الصفحات (النوع، الترقيم المطبوع، placeholder)
config/assignment.json   النماذج المعتمدة وإعدادات التشغيل (NVIDIA فقط)
config/models_catalog.json قائمة نماذج NVIDIA المتاحة عبر الحساب
schema/page.schema.json  مخطط JSON
data/pages/              صفحة JSON لكل صفحة PDF
data/reviews/            نتائج المراجعة الآلية (مع النسخة الأصلية لكل صفحة)
data/state.json          حالة التقدم والمراجعة (للاستئناف)
data/book.json           التجميع النهائي (يُبنى من الصفحات)
benchmark/               نتائج اختبار النماذج على صفحة العينة 115 (101) وسجل الفحص
scripts/                 أدوات التحويل والتحقق والمراجعة والدفع
docs/                    التوثيق: DECISIONS.md (سجل القرارات)، MODELS.md (النماذج والعطل)، STATUS.md (الحالة)، سجل الفحص
sample/                  العينة المرجعية من Gemini 4 (ground truth)
luzoom.pdf               المصدر الممسوح
nvidia_free_models.json  قائمة النماذج المجانية (مرجع)
```

## خط الأنابيب

1. `scripts/page_map.py` — توليد خريطة الصفحات.
2. `scripts/render.py` — تحويل صفحات PDF إلى صور JPEG عالية الجودة (150 dpi).
3. `scripts/init_placeholders.py` — إنشاء صفحات placeholder وتهيئة `data/state.json`.
4. `scripts/probe_nvidia.py` — فحص جاهزية Free Endpoint للصور، وإمكانية تشغيل المقارنة تلقائيًا عند العودة.
5. `scripts/benchmark.py` — اختبار نماذج NVIDIA على العينة ومقارنتها بالمرجع (دقة/سرعة/استهلاك).
6. `scripts/extract.py` — الاستخراج عبر النموذج المختار (مع إعادة المحاولة، إصلاح JSON، التحقق، الاستئناف، والدفع كل 20 صفحة).
7. `scripts/review.py` — مراجعة آلية بنموذج NVIDIA أقوى (صفحات عشوائية/مشكوك فيها/ذات تحذيرات)، مع تطبيق التصحيحات فقط بعد اجتياز المخطط.
8. `scripts/validate.py` — فحص صحة JSON واتساق الترقيم والتغطية (`يشمل_الأبيات`).
9. `scripts/build_book.py` — تجميع `data/book.json` وفحص الاكتمال.
10. `scripts/update_status.py` — توليد `docs/STATUS.md` من حالة المشروع.

## التشغيل

```bash
pip install -r requirements.txt
export NVIDIA_API_KEY=...
python scripts/page_map.py                 # (مُنفّذ) خريطة الصفحات
python scripts/init_placeholders.py        # (مُنفّذ) placeholders + state
python scripts/probe_nvidia.py --once      # هل خدمة الصور عادت؟
python scripts/benchmark.py --models qwen/qwen4-35b-a3b,nvidia/nemotron-3.5-super-vl-120b-a12b \
    --prompt poem --read-timeout 180 --retries 1
python scripts/extract.py --pages 11-30    # دفعة تجريبية (20 صفحة) ثم دفع
python scripts/extract.py --all --workers 3  # الاستكمال الكامل (حالة قابلة للاستئناف)
python scripts/review.py --random 10 --seed 101
python scripts/build_book.py               # data/book.json
```

- `scripts/extract.py` يرفض العمل إذا فشل فحص الصور المسبق (preflight) ولا يغيّر أي حالة عند العطل (exit 3).
- كل 20 صفحة مكتملة يُحدَّث `docs/STATUS.md` ويُعمل commit وpush إلى `origin/main`.
- النماذج والإعدادات في `config/assignment.json` (اختيار مبدئي إلى أن تُستأنف الخدمة ويُجرى القياس).

## حالة المشروع

- [x] فحص الكتاب وتحديد البنية والفواصل
- [x] إنشاء المستودع ودفع الهيكل الأولي
- [x] خريطة الصفحات (412 صفحة) و19 placeholder + state
- [x] المخطط + prompts الاستخراج والمراجعة
- [x] خط الأنابيب: extract / review / validate / build_book / probe / status (جاهز للعمل)
- [x] توثيق القرارات في `docs/DECISIONS.md` + لقطة سجل الفحص + وسم `v0.1-pre-outage`
- [ ] اختبار نماذج NVIDIA واختيار الأفضل (متوقف على عودة خدمة الصور من NVIDIA — 503)
- [ ] استخراج الصفحات (كل 20 صفحة push)
- [ ] المراجعة الآلية والعشوائية ثم التجميع النهائي `data/book.json`

## الاستئناف بعد إيقاف الـ VM

1. تشغيل الـ VM ثم: `git pull` و`pip install -r requirements.txt` وضبط `NVIDIA_API_KEY`.
2. `python scripts/probe_nvidia.py --once`؛ إن عادت الخدمة شغّل `benchmark` وثبّت النماذج في `config/assignment.json` (واجعل `"paused": false`).
3. `python scripts/extract.py --pages 11-30` ثم `python scripts/extract.py --all --workers 3`.
4. `python scripts/review.py --random 10 --seed 101` ثم `--warned`، وأخيرًا `python scripts/build_book.py`.

التفاصيل الكاملة في [`docs/DECISIONS.md`](docs/DECISIONS.md) (القسم 10).
