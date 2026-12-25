# نماذج NVIDIA Free Endpoint — الاختبارات والاختيار

> قاعدة المشروع: المصدر الوحيد المعتمد هو **NVIDIA Free Endpoint** (`integrate.api.nvidia.com` وغيره من نقاط NVIDIA المجانية). جُرّبت مسارات أخرى مؤقتًا أثناء العطل ثم **استُبعدت** بقرار صاحب المشروع، ولا يستخدمها خط الإنتاج.

## 1) العطل الحالي لخدمة الصور (حتى 2026-12-25 12:35 UTC)

- **الأعراض:** كل طلب `POST https://integrate.api.nvidia.com/v1/chat/completions` يحتوي جزءًا بصريًا (`image_url` صورة أو فيديو) يرجع فورًا تقريبًا:
  `HTTP 503 {"error":{"message":"content safety screening is temporarily unavailable"}}`
  بينما الطلبات النصية على النماذج نفسها ترجع `200`.
- **لا علاقة له بحجم الصورة أو نوعها:** جرّبنا PNG مولّد 240×80 بكسل، وصورة `httpbin.org/image/png`، وSample PNG، وJPEG 150dpi؛ وجرّبنا data URL وURL عاديًا، وترتيب المحتوى، والبث (`stream: true`) — كلها 503.
- **ليس خاصًا بنموذج:** qwen4-35b-a3b، nemotron-3.5-super-vl-120b-a12b، nemotron-3-nano-omni-30b-a3b-reasoning، inkling-2-mini... كلها 503 مع الصور.
- **تأكيد NVIDIA:** في منتدى المطورين الرسمي:
  - [All vision models return 503 ... (text works)](https://forums.developer.nvidia.com/t/all-vision-models-return-503-content-safety-screening-is-temporarily-unavailable-text-works/393346) — رد فريق NVIDIA (23 ديسمبر): «هذه مشكلة معروفة، والفريق يعمل عليها، تحلّوا بالصبر خلال العطلة».
  - [Nemotron 3.5 Super VL ... every request with an image or video returns 503](https://forums.developer.nvidia.com/t/nemotron-3-5-super-vl-on-the-hosted-api-every-request-with-an-image-or-video-returns-503-content-safety-screening-is-temporarily-unavailable/392968) — بدأت 19 ديسمبر 2026.
  - [HTTP 503 on Qwen4 ...](https://forums.developer.nvidia.com/t/http-503-content-safety-screening-is-temporarily-unavailable-on-qwen4-35b-a3b-nvidia-build-nim-with-png-image-input/393225)
  - [Sudden HTTP 503 ... across multiple models](https://forums.developer.nvidia.com/t/sudden-http-503-content-safety-screening-unavailable-across-multiple-nvidia-nim-models/391933)
- **الحالة:** لا يوجد workaround معروف من NVIDIA؛ لا يمكن استخراج الصور عبر واجهة NVIDIA حتى تُستأنف الخدمة. المشروع في وضع انتظار/مراقبة آلية، وخط الأنابيب جاهز للانطلاق فورًا.

## 2) فحص النماذج المتاحة (قبل/أثناء العطل)

قائمة النماذج المتاحة لحسابنا من `GET /v1/models`: 33 نموذجًا (انظر `config/models_catalog.json`). المرشحة البصرية من قائمة Free Endpoint:

| النموذج | نوعه/ملاحظاته | فحص نصي | فحص صورة (قبل استئناف الخدمة) |
|---|---|---|---|
| `qwen/qwen4-35b-a3b` | Vision-language, 35B-A3B | يعمل (~2.25s) | 503 (سلامة الصور) |
| `nvidia/nemotron-3.5-super-vl-120b-a12b` | Vision-language + reasoning | يعمل (~0.58s) | 503 |
| `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | VLM/Omni + OCR | يعمل (~0.48s) | 503 (وله تاريخ timeout عند 300s) |
| `thinkingmachines/inkling-2-mini` | Image-text-to-text | يعمل (~2.48s) | 503 |
| `thinkingmachines/inkling-2-small` | Image-text-to-text | timeout >200s | لم يُختبر |
| `moonshotai/kimi-k3.1-pro` | — | timeout >200s | 503/لم يُختبر |
| `minimaxai/minimax-m3.1-flash` | — | timeout >200s | لم يُختبر |
| `z-ai/glm-5.3-flash` | — | 502/timeout | لم يُختبر |
| `stepfun-ai/step-5-preview` | — | timeout >200s | لم يُختبر |
| `nvidia/nemotron-3.5-bolt-e4b` | — | timeout >200s | لم يُختبر |
| `nvidia/nemotron-3.5-lightning-30b-a3b` | نصي فقط | يعمل (~0.33s) | 400: «multimodal processing is not enabled» |
| `nvidia/ising-calibration-1.5-31b` | VLM | — | 400: DEGRADED |
| `google/gemma-3-12b-it`, `google/gemma-3-4b-it`, `nvidia/cosmos-reason2-8b` | — | — | 404 Function not found |

> ملاحظة: نتائج الفحص النصي والصور أعلاه جُمعت في جلسات 2026-12-25 قبل التأكيد النهائي للعطل؛ بعد عودة الخدمة تُجرى المقارنة الكاملة على صفحة العينة عبر `scripts/benchmark.py`.

## 3) خطة اختيار النماذج عند استئناف الخدمة

1. فحص الصور لكل نموذج مرشح عبر `python scripts/probe_nvidia.py --once`.
2. تشغيل `python scripts/benchmark.py --models <candidates> --prompt poem --run-tag sample101_recovery --workers 2 --read-timeout 180 --retries 1` على `sample/page_115_(101).png` (أو صورة 150dpi).
3. المقارنة تشمل: التشابه بعد تطبيع التشكيل، التشابه الحرفي مع التشكيل، صحة JSON والمخطط، تطابق عدد الأبيات وأرقامها والعنوان، الزمن، الاستهلاك، والأخطاء.
4. التوزيع المقترح (يُثبت بعد القياس):
   - **نموذج أساسي سريع/دقيق** لاستخراج الصفحات العادية (شعر ونثر).
   - **نموذج أقوى للمراجعة** العشوائية/المشكوك فيها/ذات التحذيرات.
   - ترتيب `fallbacks` لكل نوع صفحة في `config/assignment.json`.
5. تُسجَّل النتائج في `benchmark/` ويُحدَّث هذا الملف.

## 4) التحقق من `nemotron-3.5-parse` (نقطة NVIDIA منفصلة)

- `nvidia/nemotron-3.5-parse` نموذج NVIDIA (630M) لتحليل صفحات المستندات واستخراج النص/التخطيط، ومتاح عبر Free Endpoint منفصل:
  `POST https://ai.api.nvidia.com/v1/retrieval/nvidia/nemotron-3.5-parse/parse` (multipart: `document` + `options`).
- قد يكون بديلًا/مكمّلًا مجانيًا من NVIDIA لاستخراج النص الخام (OCR) إن استمر عطل مسار الدردشة متعدد الوسائط.
- **نتيجة الاختبار الحالية (2026-12-25 12:38 UTC): غير متاح حاليًا.** أُرسلت الطلبات وفق المثال الرسمي:
  - صفحة العينة PNG 441×726 → لا استجابة خلال 240 ثانية (`0 bytes`).
  - صورة مصغّرة 320×100 PNG → لا استجابة خلال 60 ثانية.
  - طلب ناقص بلا `document` (المفروض 400 فورًا) → لا استجابة خلال 20 ثانية.
  أي أن نقطة `ai.api.nvidia.com` هذه لا تستجيب أصلًا حاليًا (تُرجّح متأثرة بالعطل/الازدحام نفسه). يبقى اختبارها ممكنًا لاحقًا بعد عودة الخدمة.
- إن ثبتت فعاليته لاحقًا، يمكن ربطه بـ:
  - نموذج NVIDIA نصي (مثل `nemotron-3.5-super-vl-120b-a12b` في وضع النص) لتحويل النص الخام إلى مخطط JSON، أو
  - تحليل layout مباشرةً (العناوين/الأبيات/الشروح) وفق المخطط.
- لا يُعتمد هذا المسار إلا بعد التحقق من جودة التشكيل والنص العربي على العينة.

## 5) مسارات مستبعدة (لإغلاق الباب)

- **OpenCode free models** (`opencode/muse-ember-1.1-free` وغيره): أُجريت عليها اختبارات مؤقتة أثناء العطل (أعطت 0.9983/0.9185 على العينة) لكنها **مستبعدة** لأن الهدف هو NVIDIA، ولأن حد الاستخدام المجاني استُنفد سريعًا.
- **DeepSeek API** (`DEEPSEEK_API_KEY`): اختبار تشخيصي واحد (استهلك حدّ الإخراج في الاستدلال) و**غير مصرح** باستخدامه في الإنتاج؛ لم يُستخدم في أي صفحة من `data/pages`.
- لا توجد أي نتائج من مزوّد آخر في مستودع البيانات أو خط الإنتاج.
