# QA-MCP v2

[![CI](https://github.com/Atakan-Emre/McpTestGenerator/actions/workflows/ci.yml/badge.svg)](https://github.com/Atakan-Emre/McpTestGenerator/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/qa-mcp.svg)](https://pypi.org/project/qa-mcp/)
[![Python](https://img.shields.io/pypi/pyversions/qa-mcp.svg)](https://pypi.org/project/qa-mcp/)
[![Docker](https://img.shields.io/docker/pulls/atakanemree/qa-mcp.svg)](https://hub.docker.com/r/atakanemree/qa-mcp)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/LICENSE)

[English](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/README.md) | Türkçe

QA-MCP, yazılım testi için bir [Model Context Protocol](https://modelcontextprotocol.io) sunucusudur. Yapay zekâ asistanına ortak bir test case standardı ile test tasarlamak, kalitesini ölçmek ve sonuçları yorumlamak için deterministik tool'lar verir.

- **Tasarım:** kabul kriterlerinden, OpenAPI dokümanlarından ve mobil risklerden test case; tahmin edilmeyen, hesaplanan sınır değerler, pairwise kombinasyonlar ve cihaz matrisi.
- **Kalite kontrolü:** test case puanlama, kopya bulma, kapsam boşluğu raporu.
- **Otomasyon:** Playwright, Appium ve pytest iskeletleri; doldurulana kadar geçti değil, atlandı sayılırlar.
- **Analiz:** hataları nedenine göre gruplama; regresyonu flaky ve tarayıcıya özgü hatalardan ayırma.
- **Bağlantı:** Jira/Xray, SonarQube ve BrowserStack; siz açana kadar hepsi kapalıdır.

Yerelde `stdio` üzerinden çalışır, yapılandırma gerektirmez ve varsayılan olarak ağ bağlantısı açmaz.

## Hızlı başlangıç

Python 3.11 veya üzeri ya da Docker gerekir.

```bash
pip install qa-mcp
qa-mcp --check-config
```

Ardından sunucuyu MCP istemcinizin yapılandırmasına ekleyin:

```json
{
  "mcpServers": {
    "qa-mcp": {
      "command": "qa-mcp"
    }
  }
}
```

Docker ile, tool'ların raporları okuyabilmesi için projeyi salt okunur bağlayarak:

```json
{
  "mcpServers": {
    "qa-mcp": {
      "command": "docker",
      "args": [
        "run", "-i", "--rm",
        "-v", "/path/to/project:/workspace:ro",
        "-e", "QA_MCP_WORKSPACE_DIR=/workspace",
        "atakanemree/qa-mcp:latest"
      ]
    }
  }
}
```

Asistanınıza şunları sorabilirsiniz:

> `docs/openapi.yaml` dosyasından test case üret ve dokümanda eksik olanları listele.

> `pazartesi.xml`, `sali.xml` ve `bugun.xml` koşumlarını karşılaştır. Ne bozuldu, ne yalnızca flaky?

> Bu kullanım verisine göre hangi beş cihazda test etmeliyiz?

## Tool'lar

### Tool'lar — her zaman mevcut

Salt okunurdur ve ağa hiç çıkmazlar.

**Test case'ler**

| Tool | Amaç |
|---|---|
| `testcase_generate` | Özellik açıklaması ve kabul kriterlerinden test case üretir |
| `testcase_from_openapi` | OpenAPI 3.x veya Swagger 2.0'dan API testi türetir, dokümandaki eksikleri listeler |
| `testcase_mobile` | Mobil riskler için test üretir: kesinti, güncelleme, izin, çevrimdışı kullanım |
| `testcase_lint` | Test case'i standarda göre puanlar, her bulguyu açıklar |
| `testcase_lint_batch` | Bir koleksiyonu puanlar ve bulguları özetler |
| `testcase_normalize` | Gherkin, Markdown, JSON veya düz metni standarda çevirir |
| `testcase_find_duplicates` | Aynı şeyi farklı kelimelerle söyleyen testleri bulur |
| `testcase_export` | Gherkin, CSV, Markdown veya pytest, Playwright, Appium iskeletine aktarır |

**Test verisi ve cihazlar**

| Tool | Amaç |
|---|---|
| `testdata_boundary` | Alan kısıtlarından sınır ve geçersiz değerleri hesaplar |
| `testdata_pairwise` | Her değer ikilisini az sayıda kombinasyonla kapsar |
| `testdata_device_matrix` | Kullanıcılarınızı temsil eden en az cihazı veya tarayıcıyı seçer |

**Suite ve sonuçlar**

| Tool | Amaç |
|---|---|
| `suite_compose` | Smoke, sanity, regression, E2E, integration veya performance suite'i oluşturur |
| `suite_coverage_report` | Gereksinim, modül, risk ve senaryo kapsamını raporlar |
| `testrun_analyze` | JUnit XML veya Playwright JSON okur: ortak nedenler, regresyonlar, flaky ve tarayıcıya özgü hatalar |

**Xray dönüşümü**

| Tool | Amaç |
|---|---|
| `testcase_to_xray` | Test case'i Xray payload'ına çevirir |
| `testcase_to_xray_batch` | Birden fazla test case'i Xray payload'ına çevirir |
| `xray_get_mapping_template` | Alan eşleme şablonunu döner |

### Tool'lar — entegrasyon açıldığında yayınlanır

**Jira/Xray** — `QA_MCP_XRAY_ENABLED`

| Tool | Amaç |
|---|---|
| `xray_verify_connection` | Kimlik bilgilerini ve ait olduğu hesabı doğrular |
| `xray_get_test` | Tek bir Xray testini getirir |
| `xray_search_tests` | JQL ile test arar |
| `xray_create_test` | **Yazar.** Adımlarıyla birlikte test oluşturur |
| `xray_import_results` | **Yazar.** JUnit raporunu Test Execution olarak aktarır; Xray eşleştiremediği her sonuç için yeni Test açar |

Yazan iki tool ayrıca `QA_MCP_ENABLE_WRITE_TOOLS` gerektirir.

**SonarQube** — `QA_MCP_SONAR_ENABLED`

| Tool | Amaç |
|---|---|
| `sonar_verify_connection` | Token'ı ve proje erişimini doğrular |
| `sonar_quality_gate` | Quality gate durumu ve başarısız koşullar |
| `sonar_search_issues` | Açık bulguları listeler |
| `sonar_coverage_gaps` | Kapsanmayan satırı en çok olan dosyalar |

**BrowserStack** — `QA_MCP_BROWSERSTACK_ENABLED`

| Tool | Amaç |
|---|---|
| `browserstack_list_builds` | Son Automate veya App Automate build'lerini listeler |
| `browserstack_analyze_build` | Hangi testin her yerde, hangisinin yalnızca bazı cihazlarda kaldığını gösterir |

<details>
<summary>Prompt'lar ve resource'lar</summary>

| Prompt | Amaç |
|---|---|
| `create-manual-test` | Yapılandırılmış manuel test yazma |
| `select-smoke-tests` | Smoke suite seçme |
| `generate-negative-scenarios` | Negatif ve uç senaryolar bulma |
| `review-test-coverage` | Kapsam boşluklarını arama |
| `triage-test-failures` | Ürün hatasını flaky test ve ortam sorunundan ayırma |
| `design-api-tests` | OpenAPI testlerine iş kurallarını ekleme |

| Resource | İçerik |
|---|---|
| `qa://standards/testcase/v1` | Test case standardı |
| `qa://checklists/lint-rules/v1` | Lint kuralları ve puanlama |
| `qa://mappings/xray/v1` | Xray alan eşlemesi |
| `qa://examples/{quality}` | Örnekler: `good` veya `bad` |

</details>

## Birlikte kullanım

QA-MCP tarayıcı veya cihaz kullanmaz. Bunu yapan bir sunucuyla yan yana çalıştırın:

| İş | Kullanın |
|---|---|
| Neyin test edileceğine karar vermek, test incelemek, sonucu yorumlamak | QA-MCP |
| Tarayıcı kullanmak | [Playwright MCP](https://github.com/microsoft/playwright-mcp) |
| Telefon veya emülatör kullanmak | [Appium MCP](https://github.com/appium/appium-mcp) |
| Buluttaki gerçek cihazlarda oturum açmak | [BrowserStack MCP](https://github.com/browserstack/mcp-server) |
| SonarQube kurallarını ve hotspot'ları incelemek | [SonarQube MCP](https://github.com/SonarSource/sonarqube-mcp-server) |

## Yapılandırma

Her şey ortam değişkenleriyle ayarlanır. MCP istemcileri genellikle kabuk ortamınızı aktarmaz; değişkenleri yapılandırmadaki `env` bloğuna yazın.

| Değişken | Varsayılan | Açıklama |
|---|---|---|
| `QA_MCP_WORKSPACE_DIR` | — | Tool'ların rapor ve doküman okuyabileceği tek dizin |
| `QA_MCP_LINT_MINIMUM_SCORE` | `60` | Test case'in geçmesi için gereken puan |
| `QA_MCP_LOG_LEVEL` | `INFO` | Log seviyesi; loglar stderr'e yazılır |
| `QA_MCP_AUDIT_LOG_ENABLED` | `true` | Her çağrıyı argüman adlarıyla loglar, değerleri yazmaz |
| `QA_MCP_XRAY_ENABLED` | `false` | Jira/Xray bağlantısını açar |
| `QA_MCP_SONAR_ENABLED` | `false` | SonarQube bağlantısını açar |
| `QA_MCP_BROWSERSTACK_ENABLED` | `false` | BrowserStack bağlantısını açar |
| `QA_MCP_ENABLE_WRITE_TOOLS` | `false` | Jira'ya yazan iki tool'u yayınlar |

Entegrasyonların kimlik bilgileri [kurulum kılavuzunda](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/docs/ENTERPRISE-SETUP.md), tüm değişkenler [`.env.example`](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/.env.example) dosyasındadır.

## Güvenlik

- **Ağ:** bir entegrasyon açılana kadar kapalıdır. Eksik yapılandırma sunucuyu başlangıçta durdurur.
- **Kimlik bilgileri:** loglanmaz ve tool sonuçlarında dönmez.
- **Dosyalar:** `QA_MCP_WORKSPACE_DIR` ayarlanana kadar erişim yoktur; sonrasında yalnızca o dizin, salt okunur. Dışarı çıkan symlink'ler reddedilir.
- **Yazma:** yalnızca Jira'ya, yalnızca açıldığında; istemcilerin onay isteyebilmesi için işaretlidir.

## 1.x'ten geçiş

| Değişiklik | Yapılacak |
|---|---|
| mcp 2.x SDK gerekir | Bir şey yapmanız gerekmez; `pip install --upgrade qa-mcp` kurar, istemciler etkilenmez |
| Ayarlar `QA_MCP_` öneki aldı | Bir şey yapmanız gerekmez; 1.x adları hâlâ çalışır |
| `testcase.lint` gibi noktalı adlar kapalı | Eski bir istemci için `QA_MCP_LEGACY_TOOL_ALIASES=true` ayarlayın |
| `ENABLE_WRITE_TOOLS` artık etkili | QA-MCP Jira'ya yazmayacaksa kapalı bırakın |

## Dokümantasyon

| Doküman | İçerik |
|---|---|
| [USAGE.md](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/USAGE.md) | Her tool için istek örnekleri |
| [docs/ENTERPRISE-SETUP.md](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/docs/ENTERPRISE-SETUP.md) | Jira/Xray, SonarQube, BrowserStack ve dosya erişimi |
| [docs/CI-CD.md](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/docs/CI-CD.md) | Jenkins ve SonarQube analizi |
| [docs/PUBLISHING.md](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/docs/PUBLISHING.md) | Sürüm yayınlama |
| [CONTRIBUTING.md](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/CONTRIBUTING.md) | Geliştirme ortamı |
| [CHANGELOG.md](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/CHANGELOG.md) | Sürüm geçmişi |

## Yol haritası

- **v2'de tamamlandı:** tipli sonuçlar; Jira/Xray, SonarQube ve BrowserStack entegrasyonları; OpenAPI, mobil ve test koşumu analizi.
- **Sırada:** Xray test set ve test planları; değişen dosyalara göre test seçimi.
- **Daha sonra:** başka test yönetim sistemleri; isteğe bağlı ağ transport'u.

## Katkı

Issue ve pull request'lere açığız. Geliştirme ortamı için [CONTRIBUTING.md](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/CONTRIBUTING.md) dosyasına bakın.

## Lisans

[MIT](https://github.com/Atakan-Emre/McpTestGenerator/blob/main/LICENSE) © Atakan Emre
