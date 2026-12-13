"""P17 fixed presentation framework, explicitly excluded from novel-code claims.

No business values, enabled fields, tests or pack selectors live here. The model
must still write routes/field metadata, business validation and mapping from Spec.
The model returns these framework files unchanged; the host never repairs output.
"""

PUBLIC_SCAFFOLD_VERSION = "phase4-v17-public-scaffold"

_CART = """<html><head><title>PLAN B 주문 접수</title><link rel="stylesheet" href="/static/generated.css"></head><body><main>
<h1>임시 주문 접수</h1><p>상품 스냅샷 기준 · 결제 없는 합성 실험</p>
<form action="/checkout" method="POST">
{% for p in products %}<label>{{ p['name'] }} · {{ p['price_krw'] }}원
{% if p['available'] %}<input type="number" name="quantity__{{ p['product_id'] }}" min="0" max="99" value="0">{% endif %}</label>{% endfor %}
<label>주문 별칭<input type="text" name="customer_alias" maxlength="40" required></label>
{% for f in fields %}<label>{{ f['label'] }}
{% if f['required'] %}<input type="text" name="{{ f['name'] }}" maxlength="200" required>
{% else %}<input type="text" name="{{ f['name'] }}" maxlength="200">{% endif %}</label>{% endfor %}
<button type="submit">주문 접수</button></form></main></body></html>"""

SCAFFOLD_FILES = {
    "generated/templates/index.html": _CART,
    "generated/templates/checkout.html": _CART,
    "generated/templates/confirmation.html": "<h1>주문 접수 결과</h1><p>접수 번호는 신뢰 서비스가 저장 후 표시합니다.</p>",
    "generated/static/generated.css": (
        "body{font-family:sans-serif;background-color:#edf3fa;color:#132840;margin:0;padding:32px;}"
        "main{max-width:680px;margin:0 auto;background-color:#ffffff;padding:28px;border-radius:16px;}"
        "label{display:block;margin:16px 0;font-weight:600;}"
        "input{display:block;width:90%;padding:10px;margin:8px 0;border:1px solid #aac0d8;border-radius:6px;}"
        "button{background-color:#1459d9;color:#ffffff;padding:14px;border:0;border-radius:8px;font-size:18px;}"
    ),
}
