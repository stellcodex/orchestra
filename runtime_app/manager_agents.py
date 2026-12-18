"""Allow-listed local draft generators; no network, CAD, shell, or file mutation."""
from __future__ import annotations

CHECKLISTS = {
    "security": ["Kimlik ve rol sınırlarını belirle", "Yetki yükseltme ve izolasyon testlerini planla", "Gizli bilgi ve ağ erişimi denetimi iste"],
    "operations": ["Sağlık ve kuyruk metriği kaynaklarını belirle", "Kesinti/süre aşımı deneyi planla", "Geri alma ve işçi kapasitesini değerlendir"],
    "web": ["Ekran ve kullanıcı akışının kabul ölçütlerini belirle", "Mobil ve kontrast testlerini planla", "Giriş ve yönlendirme regresyonlarını listele"],
    "procurement": ["İhtiyaç ve teknik şartnameyi doğrula", "Teklif ve bütçe karşılaştırma şablonu hazırla", "Satın alma için ayrı yönetici onayı iste"],
    "cad3d": ["Dosya kimliği, birim, sürüm ve montaj kapsamını doğrula", "STEP/XT → GLB dönüşümü ve geometri kanıtı iste", "Ölçüm, kesit ve DFM doğrulamasını planla"],
    "drawing2d": ["Ölçek, görünüşler ve birimleri tanımla", "Tolerans ve ölçü referanslarını doğrula", "Çizim revizyonu ve kalite onayını planla"],
    "render": ["Model ve malzeme kanıtı iste", "Kamera, ışık, çözünürlük ve teslim formatını tanımla", "Önizleme ve son görsel kabul ölçütlerini belirle"],
    "project": ["Kapsam, sorumlu ve teslim ölçütlerini belirle", "Bağımlılık ve risk listesini çıkar", "Kilometre taşları için yönetici kararı iste"],
    "qa": ["Beklenen davranışı ve test verisini belirle", "Olumlu, olumsuz ve kesinti regresyonlarını planla", "Çalıştırılan test/kanıt ile atlanan testi ayır"],
    "secretariat": ["Karar ve aksiyon şablonunu oluştur", "Sorumlu, tarih ve kaynak alanlarını iste", "Gönderim öncesi ayrı onay gerektiğini belirt"],
    "management": ["Departman raporlarını ve kanıt durumunu topla", "Öncelik, risk ve engelleri sınıflandır", "Açık kararları ve sonraki adımları listele"],
}


def dispatch(job: dict) -> dict:
    department = job["department"]
    if job["action"] != "prepare_brief" or department not in CHECKLISTS:
        raise ValueError("unsupported_action")
    return {
        "kind": "local_draft",
        "department": department,
        "instruction": job["instruction"],
        "checklist": CHECKLISTS[department],
        "evidence": [],
        "verified": False,
        "note": "Taslak hazırlandı. Dış sistem veya CAD dosyası incelenmedi; gerçek yürütme ve sonuç kanıtı yok.",
    }
