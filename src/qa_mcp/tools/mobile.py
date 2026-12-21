"""
Mobile Test Design Tools.

What to test on a phone, and on which phones. Driving the device is left to
Appium and the MCP servers built for it.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from qa_mcp.core.errors import InvalidInputError
from qa_mcp.core.models import Priority, RiskLevel, ScenarioType, TestCase, TestStep

PLATFORMS = ("android", "ios")

# Below this share an OS version does not earn a device of its own.
MIN_OS_SHARE = 5.0


# -- checklist -------------------------------------------------------------


@dataclass(frozen=True)
class _Check:
    """One mobile concern. ``feature`` is None when it applies to every app."""

    feature: str | None
    title: str
    steps: tuple[tuple[str, str], ...]
    expected: str
    risk: RiskLevel = RiskLevel.MEDIUM
    scenario: ScenarioType = ScenarioType.EDGE_CASE
    precondition: str = "Kullanıcı oturum açmış ve ana ekranda"
    platforms: tuple[str, ...] = PLATFORMS


_CHECKS = (
    _Check(
        None,
        "Önceki sürümden güncelleme kullanıcı verisini korur",
        (
            (
                "Mağazadaki güncel sürümü kurup oturum açın ve veri oluşturun",
                "Oluşturulan veri listede görünür",
            ),
            (
                "Test edilen sürümü uygulamayı silmeden üzerine kurun",
                "Kurulum hata vermeden tamamlanır",
            ),
            ("Uygulamayı açın", "Oturum açık kalır ve veriler eksiksiz görünür"),
        ),
        "Güncelleme sonrası oturum ve kullanıcı verisi korunur",
        RiskLevel.HIGH,
        ScenarioType.POSITIVE,
        "Cihazda uygulamanın hiçbir sürümü kurulu değil",
    ),
    _Check(
        None,
        "Gelen arama sırasında yarım kalan işlem korunur",
        (
            ("Bir formu yarısına kadar doldurun", "Girilen değerler alanlarda görünür"),
            ("Cihazı başka bir telefondan arayıp çağrıyı yanıtlayın", "Çağrı ekranı öne gelir"),
            ("Çağrıyı bitirip uygulamaya dönün", "Aynı form, girilen değerlerle görünür"),
        ),
        "Kesinti sonrası kullanıcı kaldığı yerden devam eder",
        RiskLevel.HIGH,
    ),
    _Check(
        None,
        "Sistem arka planda sonlandırınca ekran durumu geri yüklenir",
        (
            (
                "Alt seviye bir ekrana gidip uygulamayı arka plana alın",
                "Cihazın ana ekranı görünür",
            ),
            (
                "Uygulama sürecini geliştirici araçlarıyla sonlandırın",
                "Süreç çalışan süreçler listesinden çıkar",
            ),
            (
                "Uygulamayı son uygulamalar listesinden açın",
                "Son ekran veya ana ekran hatasız açılır",
            ),
        ),
        "Uygulama çökmeden açılır ve kaydedilmiş veri kaybolmaz",
        RiskLevel.HIGH,
    ),
    _Check(
        None,
        "Ekran döndürme girilen veriyi ve düzeni korur",
        (
            ("Bir formu dikey konumda doldurun", "Girilen değerler alanlarda görünür"),
            ("Cihazı yatay konuma çevirin", "Değerler korunur, hiçbir öğe ekran dışına taşmaz"),
            ("Cihazı dikey konuma geri çevirin", "Form ilk düzeniyle ve aynı değerlerle görünür"),
        ),
        "Döndürme veri kaybına veya bozuk düzene yol açmaz",
    ),
    _Check(
        None,
        "Wi-Fi'dan mobil veriye geçişte işlem tamamlanır",
        (
            ("Wi-Fi bağlıyken uzun süren bir yükleme başlatın", "İlerleme göstergesi görünür"),
            ("Yükleme sürerken Wi-Fi'ı kapatın", "Uygulama mobil veriyle devam eder"),
            (
                "Yüklemenin bitmesini bekleyip listeyi yenileyin",
                "Yüklenen kayıt listede bir kez görünür",
            ),
        ),
        "Ağ değişimi işlemi bozmaz ve mükerrer kayıt oluşturmaz",
        RiskLevel.HIGH,
    ),
    _Check(
        None,
        "En büyük yazı boyutunda ekranlar kullanılabilir kalır",
        (
            (
                "Sistem ayarlarından yazı boyutunu en büyüğe getirin",
                "Sistem ekranları büyük yazıyla görünür",
            ),
            (
                "Uygulamanın ana akışındaki ekranları gezin",
                "Metinler kesilmez ve düğmeler dokunulabilir kalır",
            ),
        ),
        "Büyük yazı kullanan kişi ana akışı tamamlayabilir",
        RiskLevel.LOW,
    ),
    _Check(
        None,
        "Ekran okuyucu ile ana akış tamamlanır",
        (
            (
                "TalkBack veya VoiceOver'ı açıp uygulamayı başlatın",
                "Odaklanan her öğe sesli okunur",
            ),
            (
                "Ana akışı yalnızca ekran okuyucu hareketleriyle ilerletin",
                "Her düğmenin anlamlı bir adı okunur",
            ),
        ),
        "Ana akış ekrana bakmadan tamamlanabilir",
    ),
    _Check(
        None,
        "Karanlık modda metin ve simgeler okunur kalır",
        (
            (
                "Uygulama açıkken sistem temasını karanlık moda alın",
                "Uygulama yeni temaya geçer veya açık temada kalır",
            ),
            (
                "Ana akıştaki ekranları gezin",
                "Zeminle aynı renkte kalan metin veya simge görünmez",
            ),
        ),
        "Tema değişimi hiçbir içeriği görünmez yapmaz",
        RiskLevel.LOW,
    ),
    _Check(
        None,
        "Geri hareketi beklenen ekrana götürür",
        (
            (
                "Ana ekrandan üç seviye derine inin",
                "Her seviyede ilgili ekranın başlığı görünür",
            ),
            (
                "Sistem geri hareketini üç kez yapın",
                "Ekranlar ters sırayla kapanır ve ana ekran görünür",
            ),
        ),
        "Geri hareketi ekran atlamaz ve uygulamayı erken kapatmaz",
        platforms=("android",),
    ),
    _Check(
        "offline",
        "Çevrimdışı yapılan değişiklik bağlantı gelince eşitlenir",
        (
            (
                "Uçak modunu açıp bir kaydı düzenleyin",
                "Değişiklik yerelde görünür ve eşitlenmediği belirtilir",
            ),
            ("Uygulamayı kapatıp yeniden açın", "Değişiklik hâlâ görünür"),
            ("Uçak modunu kapatın", "Değişiklik sunucuya bir kez iletilir"),
        ),
        "Çevrimdışı değişiklik kaybolmaz ve mükerrer kayıt oluşturmaz",
        RiskLevel.HIGH,
    ),
    _Check(
        "camera",
        "Kamera izni reddedilince alternatif yol sunulur",
        (
            ("Kamera gerektiren özelliği açın", "Sistem izin penceresi görünür"),
            ("İzni reddedin", "İznin neden gerektiği açıklanır ve ayarlara yönlendirme görünür"),
            ("İzni ayarlardan verip uygulamaya dönün", "Kamera önizlemesi görünür"),
        ),
        "Reddedilen izin uygulamayı çıkmaza sokmaz",
        scenario=ScenarioType.NEGATIVE,
        precondition="Uygulamaya kamera izni daha önce verilmemiş",
    ),
    _Check(
        "location",
        "Yaklaşık konum izniyle özellik çalışmaya devam eder",
        (
            ("Konum gerektiren özelliği açın", "Sistem izin penceresi görünür"),
            (
                "Yalnızca yaklaşık konuma izin verin",
                "Sonuçlar yaklaşık konuma göre listelenir",
            ),
            (
                "İzni ayarlardan tamamen kaldırıp uygulamaya dönün",
                "Konumu elle girme seçeneği görünür",
            ),
        ),
        "Kısıtlı konum izni hataya veya boş ekrana yol açmaz",
        scenario=ScenarioType.NEGATIVE,
        precondition="Uygulamaya konum izni daha önce verilmemiş",
    ),
    _Check(
        "notifications",
        "Bildirime dokunmak kapalı uygulamada doğru ekranı açar",
        (
            (
                "Uygulamayı tamamen kapatıp bir test bildirimi gönderin",
                "Bildirim merkezinde bildirim görünür",
            ),
            ("Bildirime dokunun", "Bildirimin ilgili olduğu kaydın ekranı açılır"),
            ("Geri dönün", "Uygulamanın ana ekranı görünür"),
        ),
        "Bildirim, uygulama kapalıyken de doğru içeriğe götürür",
        scenario=ScenarioType.POSITIVE,
        precondition="Bildirim izni verilmiş ve kullanıcı oturum açmış",
    ),
    _Check(
        "deep_links",
        "Oturum gerektiren deep link giriş sonrası hedefi açar",
        (
            ("Oturumu kapatıp e-postadaki bağlantıya dokunun", "Uygulama giriş ekranını gösterir"),
            (
                "Geçerli kullanıcı bilgileriyle giriş yapın",
                "Bağlantının gösterdiği ekran açılır",
            ),
            (
                "Var olmayan bir kayda ait bağlantıya dokunun",
                "Kaydın bulunamadığını belirten mesaj görünür",
            ),
        ),
        "Bağlantı hedefi giriş adımında kaybolmaz",
        precondition="Uygulama kurulu ve kullanıcının geçerli bir hesabı var",
    ),
    _Check(
        "biometrics",
        "Biyometrik doğrulama başarısız olunca PIN ile girilir",
        (
            ("Uygulamayı açın", "Biyometrik doğrulama penceresi görünür"),
            (
                "Kayıtlı olmayan bir parmak veya yüzle art arda deneyin",
                "Deneme sınırı sonrası PIN seçeneği görünür",
            ),
            ("Geçerli PIN'i girin", "Ana ekran açılır"),
        ),
        "Kullanıcı biyometri olmadan da güvenli biçimde giriş yapar",
        RiskLevel.HIGH,
        ScenarioType.NEGATIVE,
        "Biyometrik giriş uygulamada etkinleştirilmiş",
    ),
    _Check(
        "biometrics",
        "Cihaza yeni parmak izi eklenince yeniden doğrulama istenir",
        (
            (
                "Cihaz ayarlarından yeni bir parmak izi veya yüz ekleyin",
                "Yeni kayıt cihaz ayarlarında görünür",
            ),
            (
                "Uygulamayı açıp yeni kayıtla giriş yapmayı deneyin",
                "Biyometrik giriş reddedilir ve parola istenir",
            ),
        ),
        "Sonradan eklenen biyometri mevcut hesaba erişim sağlamaz",
        RiskLevel.CRITICAL,
        ScenarioType.NEGATIVE,
        "Biyometrik giriş uygulamada etkinleştirilmiş",
    ),
    _Check(
        "payments",
        "Ödeme sırasında bağlantı kesilince çift çekim olmaz",
        (
            (
                "Test kartıyla ödemeyi onaylayıp hemen uçak modunu açın",
                "Ödeme sonucunun bilinmediği belirtilir",
            ),
            (
                "Uçak modunu kapatıp siparişlerim ekranını yenileyin",
                "Siparişin güncel ödeme durumu görünür",
            ),
            (
                "Ödeme sağlayıcının test panelini kontrol edin",
                "Sipariş için en fazla bir çekim görünür",
            ),
        ),
        "Kesinti hiçbir durumda birden fazla çekime yol açmaz",
        RiskLevel.CRITICAL,
        ScenarioType.NEGATIVE,
        "Sepette ürün var ve ödeme ekranı açık",
    ),
    _Check(
        "forms",
        "Ekran klavyesi etkin alanı ve gönder düğmesini kapatmaz",
        (
            (
                "Formun en altındaki alana dokunun",
                "Klavye açılır ve etkin alan klavyenin üstünde görünür",
            ),
            (
                "Klavyeyi kapatmadan gönder düğmesine ulaşın",
                "Düğme kaydırılarak görünür ve dokunulabilir",
            ),
        ),
        "Form klavye açıkken de tamamlanabilir",
        scenario=ScenarioType.POSITIVE,
    ),
)

FEATURES = tuple(dict.fromkeys(check.feature for check in _CHECKS if check.feature))

_PRIORITY = {
    RiskLevel.CRITICAL: Priority.P0,
    RiskLevel.HIGH: Priority.P1,
    RiskLevel.MEDIUM: Priority.P2,
    RiskLevel.LOW: Priority.P3,
}


def mobile_testcases(
    app_name: str,
    features: list[str] | None = None,
    platforms: list[str] | None = None,
) -> dict:
    """
    Test cases for what breaks on a phone but not on a desktop.

    Args:
        app_name: Name used in the generated cases
        features: Which of ``FEATURES`` the app uses; the rest are listed, not generated
        platforms: 'android', 'ios' or both (default)

    Returns:
        Dictionary containing the test cases and the features left out
    """
    app = " ".join(app_name.split())
    if not app:
        raise InvalidInputError("app_name boş olamaz.")
    chosen = set(features or [])
    targets = [p for p in PLATFORMS if p in (platforms or PLATFORMS)]
    unknown = [*sorted(chosen - set(FEATURES)), *sorted(set(platforms or []) - set(PLATFORMS))]
    if unknown:
        raise InvalidInputError(f"Bilinmeyen değer: {', '.join(unknown)}")

    cases = [
        _build(app, check, [p for p in targets if p in check.platforms])
        for check in _CHECKS
        if (check.feature is None or check.feature in chosen)
        and set(check.platforms) & set(targets)
    ]
    return {
        "app_name": app,
        "testcases": [case.model_dump(mode="json") for case in cases],
        "total": len(cases),
        "features_not_covered": [f for f in FEATURES if f not in chosen],
    }


def _build(app: str, check: _Check, platforms: list[str]) -> TestCase:
    return TestCase(
        id=f"TC-{uuid.uuid4().hex[:8].upper()}",
        title=check.title,
        description=f"{app} mobil uygulaması: {check.expected}.",
        module="mobile",
        feature=check.feature or "platform",
        scenario_type=check.scenario,
        risk_level=check.risk,
        priority=_PRIORITY[check.risk],
        preconditions=[f"{app} test edilen cihazda hazır", check.precondition],
        steps=[
            TestStep(step_number=number, action=action, expected_result=result)
            for number, (action, result) in enumerate(check.steps, start=1)
        ],
        expected_result=check.expected,
        tags=["mobile", *platforms],
        labels=["regression", "mobile"],
    )


# -- device matrix ---------------------------------------------------------


def device_matrix(
    devices: list[dict[str, Any]],
    target_coverage: float = 80.0,
    max_devices: int | None = None,
) -> dict:
    """
    Pick the fewest devices worth testing on, from real usage figures.

    Taking the most used devices alone would leave out whole platforms and OS
    versions, which is where compatibility bugs are. So every platform gets a
    device first, then every OS version with a real share, then usage decides.

    Args:
        devices: Each with name, platform, os_version and usage (percent or users)
        target_coverage: Percent of the listed usage to reach
        max_devices: Upper bound, which wins over the target

    Returns:
        Dictionary containing the devices in the order they were chosen, the
        usage they cover, and what the limit left out
    """
    total = sum(d["usage"] for d in devices)
    if total <= 0:
        raise InvalidInputError("En az bir cihazın kullanım değeri sıfırdan büyük olmalı.")
    limit = len(devices) if max_devices is None else max_devices
    # Stable, so equal usage keeps the caller's order.
    ranked = sorted(devices, key=lambda d: -d["usage"])

    selected: list[dict[str, Any]] = []
    covered = 0.0

    def pick(device: dict[str, Any], reason: str) -> None:
        nonlocal covered
        covered += device["usage"]
        selected.append(
            {
                **device,
                "reason": reason,
                "cumulative_coverage_percent": round(covered / total * 100, 1),
            }
        )
        ranked.remove(device)

    def cover(key: Any, minimum: float, reason: str) -> list[str]:
        """Give each group its most used device; return the groups that got none."""
        share: dict[Any, float] = defaultdict(float)
        for device in devices:
            share[key(device)] += device["usage"] / total * 100
        missed = []
        for group in sorted(share, key=lambda g: -share[g]):
            if share[group] < minimum or any(key(s) == group for s in selected):
                continue
            if len(selected) < limit:
                pick(next(d for d in ranked if key(d) == group), reason)
            else:
                missed.append(" ".join(group))
        return missed

    missed = cover(lambda d: (d["platform"],), 0.0, "platformu temsil ediyor")
    missed += cover(
        lambda d: (d["platform"], _major(d["os_version"])),
        MIN_OS_SHARE,
        "işletim sistemi sürümünü temsil ediyor",
    )
    while ranked and len(selected) < limit and covered / total * 100 < target_coverage:
        pick(ranked[0], "kullanım oranı yüksek")

    coverage = round(covered / total * 100, 1)
    recommendations = []
    if coverage < target_coverage:
        recommendations.append(
            f"Cihaz sınırı nedeniyle hedefin altında kalındı: %{coverage:g} / %{target_coverage:g}."
        )
    if missed:
        recommendations.append(
            f"Cihaz ayrılamayanlar: {', '.join(missed)}. Bunları emülatör veya simülatörde koşun."
        )
    return {
        "selected": selected,
        "coverage_percent": coverage,
        "target_reached": coverage >= target_coverage,
        "not_represented": missed,
        "omitted_devices": len(ranked),
        "recommendations": recommendations,
    }


def _major(version: str) -> str:
    return version.strip().partition(".")[0]
