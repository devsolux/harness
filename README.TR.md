# Harness

**Harness modeli değil, sistemi optimize eder.**

**Claude Code ve Codex CLI için kanıta dayalı agent-harness iyileştirmesi.**

**Birincil hedef:** Linux / Python 3.12 · **Lisans:** [`LICENSE`](LICENSE) ve [`NOTICE`](NOTICE) dosyalarına bakın

**Diller:** [English](README.md) · [Deutsch](README.DE.md) · **Türkçe**

> [!IMPORTANT]
> **Sürüm durumu: ENGELLİ — üretime hazır değil.** Yerel Codex ve Claude Code iyileştirmesi uçtan uca **uygulanmıştır** (sandbox içinde ana makine yürütmesi, kimlik bilgisini yalıtan sağlayıcı ağ geçidi, katı istek sınırları, bağımsız doğrulama, özete bağlı benimseme). Ana makine sadakati gerçek CLI'larla bir geri döngü (loopback) sağlayıcısına karşı doğrulandı. Barındırılan CI, Bubblewrap sandbox testleri ve Ubuntu 24.04 üzerinde vekil bir CLI ile canlı yerel başlatma dahil olmak üzere geçti. Desteklenen root olmayan bir Linux ana makinesinde kimliği doğrulanmış bir sağlayıcıyla canlı kabul **henüz yapılmadı**; kaynak hakları incelemesi ve herkese açık yayın hâlâ açıktır. [Sürüm kapılarına](docs/RELEASE.md) ve [doğrulama kanıtlarına](docs/VERIFICATION.md) bakın.

## Genel bakış

Harness, model ağırlıklarını yeniden eğitmek veya agent'ı değiştirmek yerine **bir kodlama agent'ını çevreleyen talimatları ve yapılandırmayı** değerlendirir. Bir agent'ın çalışma düzenindeki değişiklikleri **ölçülebilir, tekrarlanabilir ve geliştirici onayına bağlı** hâle getirir.

Desteklenen yüzeyler, yalnızca sizin listelediğiniz dosyalarla sınırlı olarak, Codex için `AGENTS.md` ve `.agents/skills/<name>/SKILL.md`, Claude Code için `CLAUDE.md` ve `.claude/skills/<name>/SKILL.md` dosyalarıdır. Harness, **Propose–Probe–Compose** araştırma çekirdeğini korur ve tek bir yerel Python çalışma zamanı, paylaşılan ana makine Skill'leri, sıkı proje sınırları, yerel ana makine yürütmesi, bağımsız doğrulama ve ayrı bir benimseme kapısı ekler.

### Harness ne kazandırır?

- **Sezgi yerine kanıt:** Bir aday, taze yerel çalıştırmalar ve aynı onaylı kontrollerle değiştirilmemiş temel çizgiyle karşılaştırılır.
- **Kontrollü deneyler:** Aday dosyalar, çalıştırmalar ve kanıtlar çalışma projenizin dışında kalır.
- **Açık sahiplik:** Seçim, değişikliği uygulama izni değildir; benimsemeyi yalnızca siz onaylayabilirsiniz.
- **Uygulanan sınırlar:** Süre, oturumlar, eşzamanlılık ve sağlayıcı istekleri modelin dışında katı sınırlardır; token ve tahmini maliyet sınırları istekler arasında uygulanır.
- **Tek ürün çekirdeği, iki ana makine:** Aynı çalışma zamanı ve `setup` / `refine` / `review` Skill'leri Claude Code ile Codex CLI'yı yönetir.

## Nasıl çalışır?

```text
Geliştirici: proje + görev + onaylı dosyalar + kabul kontrolleri + sınırlar
                           |
        Harness CLI / ön kontrol (sandbox, ana makine ikilisi, bütçe, kimlik bilgisi)
                           |
        Mevcut çekirdek: temel çizgi -> Propose -> Probe -> Compose -> Select
                           |
     Bubblewrap içinde ağsız yerel oturumlar (Codex CLI veya Claude Code)
                 |                                   |
     loopback yönlendirici  -->  sağlayıcı ağ geçidi (kimlik bilgisini tutar,
                                 istekleri sınırlar, token ve maliyeti ölçer)
                           |
     Bağımsız doğrulama: taze temel çizgi ve aday çalıştırmaları + onaylı kontroller
                           |
          Uygunluk (improved / unchanged / regressed / indeterminate)
                           |
         Tam farkı inceleme -> açık benimseme -> güvenli geri alma
```

Araştırma çekirdeği öneri, deneme, birleştirme ve deneysel seçimden sorumludur. Ürün katmanı **kapsam doğrulaması, yürütme politikası, sandbox ve ağ geçidi, kanıt, uygunluk ve benimsemeden** sorumludur. Ne model ne de bir eklenti Skill'i harcamayı yetkilendirebilir, kapsamı genişletebilir veya canlı projenizi değiştirebilir.

**Önemli ayrım:** `k=1` durumunda çekirdek tek nihai adayı önemsiz biçimde seçer. Bu, iyileşmenin kanıtı **değildir**. Bir aday ancak bağımsız doğrulama tüm onaylı kontrollerin geçtiğini, en az bir temel çizgi hatasının düzeldiğini, gerileme olmadığını ve tekrarların tutarlı olduğunu gösterdiğinde uygundur. Aksi hâlde Harness **No demonstrated improvement** bildirir.

## Özellikler ve sürüm durumu

| Alan | Bu paketteki durum | Önemli sınırlama |
| --- | --- | --- |
| Python çalışma zamanı | Sürümlü wheel, `harness` CLI, yapılandırılmış JSON hataları | Birincil hedef Linux / Python 3.12 |
| Yerel Codex iyileştirmesi | Uygulandı: `refine --allow-model-calls` | Linux'ta kimliği doğrulanmış canlı kabul henüz kaydedilmedi |
| Yerel Claude Code iyileştirmesi | Uygulandı: ayrı çalıştırma ve öneri profilleri | Linux'ta kimliği doğrulanmış canlı kabul henüz kaydedilmedi |
| Sağlayıcı ağ geçidi | Kimlik bilgisi yalıtımı, katı istek sınırı, token/maliyet sınırları, model sabitleme | Maliyet, yapılandırılmış fiyatlardan bir tahmindir; faturalama sınırı değildir |
| Ana makine sadakati | Gerçek CLI'lar aday talimatları ve Skill'leri yükler (Claude varsayılan ayar kaynaklarıyla; `--setting-sources` bayrağı yok); öneri oturumu düzenlenen harness'ı yok sayar | Loopback sağlayıcıyla Bubblewrap dışında ve Linux çalışma alanı imajında Bubblewrap içinde doğrulandı |
| Mevcut aday değerlendirmesi | Tekrarlanan temel çizgi/aday kontrolleri | Çalışan bir Linux sandbox'ı gerekir |
| İnceleme ve benimseme | Mühürlü kayıtlar, fark incelemesi, yazılan özet, yedekler, geri alma/kurtarma | Asla otomatik değildir |
| Eklenti paketleme | Tek paylaşılan Skill paketi, Claude ve Codex katalogları | Herkese açık Git marketplace kurulumu doğrulanmadı |

## Gereksinimler

- Linux üzerinde **Python 3.12**. Diğer sürümler ve platformlar üretimde desteklenmez.
- Kurulu, sürümü eşleşen bir Harness wheel'i.
- `evaluate` ve yerel `refine` için: `harness doctor` kontrolünden geçen çalışan bir **Bubblewrap** sandbox'ına sahip **root olmayan bir Linux hesabı**. Eksik yalıtım güvenli biçimde başarısız olur; güvensiz bir geri dönüş yoktur.
- **macOS** (Apple Silicon veya Intel) üzerinde ya da Bubblewrap bulunmayan bir Linux ana makinesinde: **Linux çalışma alanı imajı** (`make docker-build`, ardından `harness` yerine `harness-docker`). Değiştirilmemiş çalışma zamanını Docker içinde Ubuntu 24.04 üzerinde Bubblewrap ile çalıştırır; konteyner Linux ana makinesinin yerine geçer, bir sandbox değildir. Bkz. [INSTALL.md](docs/INSTALL.md#run-on-macos-or-without-bubblewrap-the-linux-workspace-image).
- Yerel `refine` için: ana makine CLI'sının `/usr` veya `/opt` altında **root'a ait sistem kurulumu** (`~/.local/bin` gibi kullanıcının yazabildiği kurulumlar reddedilir), **Claude.ai veya ChatGPT abonelik oturumunuz** (`harness login claude` veya `harness login codex`, varsayılan) ya da kendi terminalinizde dışa aktardığınız bir sağlayıcı **API anahtarı** ve incelenmiş bir `native` yapılandırma bölümü.
- Eklenti kurulumu Python çalışma zamanını, ana makine CLI'sını veya kimlik bilgilerini **kurmaz**.

## Hızlı başlangıç: Çevrimdışı çalışma zamanı

Kurmadan önce yapıtları **güvenilir bir sürüm sağlama toplamına** karşı doğrulayın:

```bash
sha256sum --check SHA256SUMS
python3.12 -m venv .venv
.venv/bin/python -m pip install dist/harness-*-py3-none-any.whl
.venv/bin/harness --version
.venv/bin/harness doctor --json
.venv/bin/harness demo --mode parallel --k 1 --json
```

`doctor` salt okunurdur ve yerel önkoşullar eksik olduğunda sıfırdan farklı bir durum döndürür. Demo model çağrısı yapmaz ve çağıran projeyi değiştirmez. Çalışma zamanının zorunlu üçüncü taraf Python bağımlılığı yoktur.

## macOS'ta hızlı başlangıç: Linux çalışma alanı imajı

`evaluate`, yerel `refine` ve uygulama Linux sandbox'ına ihtiyaç duyar; bu nedenle
kurulu `harness` bunları macOS'ta reddeder. Docker Desktop çalışırken bir checkout
içinden:

```bash
make docker-build
make docker-doctor
harness-docker doctor --json
harness-docker login claude   # or: harness-docker login codex
```

`docker-build`, `make dist`'in az önce ürettiği wheel'den `harness:1.0.0` imajını (ve
test paketi için bir `-dev` imajı) oluşturur: ana makinenin mimarisi (arm64 veya amd64)
için Ubuntu 24.04, sistem Bubblewrap'i ve `prlimit` ile çalışma zamanının güvenilir
yürütülebilir denetimlerinden geçen, root'a ait Claude Code 2.1.292 ve Codex CLI
0.163.0 kurulumları. `harness-docker` (wheel ile kurulur) değiştirilmemiş `harness`
komutunu bu imajın içinde çalıştırır: projeyi, görevi, yapılandırmayı ve adayı gerçek
mutlak yollarında bağlar (komut uygulama veya geri yükleme yapmıyorsa salt okunur),
çalışma durumunu `harness-state` adlı birimde, abonelik oturumlarını `harness-auth`
adlı birimde tutar, API anahtarlarını yalnızca değişken adıyla ve yalnızca `doctor` ile
`refine` komutlarına aktarır ve `login` ile model çağıran bir `refine` dışında
konteynere ağ vermez. Aşağıdaki bölümlerdeki her
komutun başına `harness` yerine `harness-docker` yazın; `diff`, `adopt`, `rollback`
ve `recover` ayrıca komuttan önce `--mount /mutlak/proje` gerektirir (`diff` için
`:ro` yeterlidir), çünkü projeyi komut satırı değil çalıştırma kaydı adlandırır. Konteyner Linux ana makinesinin
yerine geçer: içindeki Bubblewrap sandbox olmaya devam eder ve Docker arka plan
programı ana makinede root ile eşdeğerdir. Ayrıntılar ve sorun giderme:
[INSTALL.md](docs/INSTALL.md).

## Bir projeyle çalışma

### 1. Yapılandırma oluşturun ve inceleyin

```bash
harness init --project /absolute/project --host codex
harness init --project /absolute/project --host codex --native-model MODEL \
  --output /absolute/work/harness-config.json
```

İlk komut çevrimdışı bir yapılandırmayı **yazdırır**; ikincisi incelenebilir bir `native` bölümüyle yeni bir dosya yazar ve mevcut bir dosyanın üzerine asla yazmaz. Her ikisi de üst düzeydeki `README.md` dosyasını ve `tests/` altındaki her dosyayı girdi olarak önerir (test dosyalarını ayrıca `protected_paths` olarak, sembolik bağlantıları izlemeden) ve var olmayan her önerilen girdiyi `missing_paths` içinde listeler; denetimlerinizin içe aktardığı her kaynak dosyayı ekleyin. Görevi, tam `input_paths`, `editable_paths` ve `protected_paths` listelerini, kabul komutlarını, tekrarları ve her bütçe alanını inceleyin. `init`, `native.auth_mode: subscription` yazar (bir anahtar için `--auth-mode api_key` ekleyin). `api_key` modunda sağlayıcının **güncel token fiyatlarını** ve sıfırdan büyük bir `budget.max_estimated_cost_usd` değerini girmelisiniz; bunlar sıfır olduğu sürece yerel yürütme reddedilir. Abonelikte sıfır kalabilirler, çünkü kullanımı plan ölçer.

| Alan | Anlamı |
| --- | --- |
| `budget.max_wall_seconds` | Tüm çalışma için katı süre sınırı |
| `budget.max_model_calls` | Ağ geçidinin iletmeden önce saydığı katı sağlayıcı istek sınırı |
| `budget.max_estimated_cost_usd` | Gözlenen tokenlar ve yapılandırılmış fiyatlardan tahmini maliyet sınırı |
| `budget.max_concurrency` | Eşzamanlı yerel oturumlar için katı sınır |
| `native.max_sessions` | Yerel CLI oturumları için katı sınır (çalıştırmalar, öneriler, doğrulama) |
| `native.max_total_tokens` | İstekler arasında uygulanan token sınırı |
| `native.auth_mode` | `subscription` (varsayılan): `harness login` ile saklanan Claude.ai veya ChatGPT oturumu, planla ölçülür; ya da `api_key` |
| `native.credential_env` | `api_key` modu: API anahtarı değişkeninin adı (asla değeri değil): `OPENAI_API_KEY`/`CODEX_API_KEY` (Codex), `ANTHROPIC_API_KEY` (Claude) veya `HARNESS_<NAME>_API_KEY`. Abonelik modu: Claude için `CLAUDE_CODE_OAUTH_TOKEN`, Codex için ayarlanmaz |
| `native.credential_file` | Oturum dosyasının isteğe bağlı mutlak yolu (varsayılan `~/.config/harness/claude-oauth-token`; Codex: `$CODEX_HOME/auth.json`) |
| `protected_paths` | Her doğrulama kontrolünden önce geri yüklenen onaylı girdiler (genellikle kabul testleri) |

Yalnızca açıkça listelenen talimat dosyaları düzenlenebilir. Dizinler, glob'lar, sembolik bağlantılar, gizli bilgiler, hook'lar, MCP ayarları ve diğer ana makine yapılandırmaları izin verilen yüzeyin dışındadır. Doğrulama komutları kabuk dizgeleri değil **argüman dizileridir**.

### 2. İyileştirmeyi yalnızca önizleyin

```bash
harness refine --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --mode parallel --k 1 --dry-run --json
```

Kuru çalıştırma kapsamı doğrular, oturum tahminini, uygulanan her sınırı ve bir boyutlandırma özetini yazdırır, onaylı denetimleri sandbox sözleşmesine göre önceden inceler ve yerel hazırlık sorunlarını ve önerilerini listeler. **Model çağrısı yapmaz, proje komutu çalıştırmaz ve durum yazmaz**.

### 3. Yerel iyileştirmeyi çalıştırın (açıkça yetkilendirilmiş)

```bash
harness refine --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --mode parallel --k 1 --allow-model-calls --json
```

Önce `harness login claude` veya `harness login codex` ile bir kez oturum açın (ya da `api_key` modunda `native.credential_env` ile adlandırılan kimlik bilgisini kendi terminalinizde dışa aktarın). Harness değiştirilmemiş temel çizgiyi, mevcut Propose–Probe–Compose özyinelemesini ve seçimini, ardından bağımsız doğrulamayı çalıştırır: temel çizginin ve seçilen adayın taze, dönüşümlü yerel çalıştırmaları ve her birinin ardından ağsız bir sandbox'ta onaylı kontroller. `--allow-model-calls` olmadan anahtarınızı ücretlendiren veya plan kotanızı kullanan hiçbir şey çalışmaz. Kimlik bilgisi üst süreçte kalır; her sandbox oturumu iptal edilebilir bir token alır. Varsayılan olmayan bir `native.upstream_base_url` ayrıca `--allow-upstream HOST` gerektirir. Canlı projeye yazılmaz.

### 4. Mevcut bir adayı değerlendirin

```bash
harness evaluate --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --candidate-dir /absolute/work/candidate --json
```

Bu, elinizdeki bir adayı aynı onaylı kontrollerle ve model çağrısı olmadan karşılaştırır.

### 5. İnceleyin, uygulayın veya geri alın

```bash
harness inspect RUN_ID --json
harness diff RUN_ID --candidate candidate
harness adopt RUN_ID --candidate candidate
harness rollback ADOPTION_ID
```

Benimseme ve geri alma tam farkı gösterir ve **tam özeti denetleyen terminale kendiniz yazmanızı** ister. `--yes` anahtarı ve modelin sağladığı bir yetkilendirme yoktur. Değişen onaylı dosyalar benimsemeyi, benimsenen dosyalardaki düzenlemeler geri almayı engeller. İlgisiz proje dosyaları korunur. Durum varsayılan olarak `${XDG_STATE_HOME:-~/.local/state}/harness` altındadır; seçtiğiniz `--state-dir` değerini tutarlı biçimde kullanın.

## Claude Code ve Codex eklenti kurulumu

Eklenti, ana makineye özgü manifestlerle tek bir kanonik `setup` / `refine` / `review` Skill paketi içerir. **Bunlar amaçlanan herkese açık kurulum komutlarıdır; yayımlanmış veya doğrulanmış bir sürüm iddiası değildir:**

```bash
# Claude Code — doğrulanmış herkese açık yayımdan sonra
claude plugin marketplace add https://github.com/devsolux/harness
claude plugin install harness@devsolux-harness

# Codex CLI — doğrulanmış herkese açık yayımdan sonra
codex plugin marketplace add devsolux/harness
codex plugin add harness@devsolux-harness
```

Bir çalışma kopyasından `make install-claude-local` / `make install-codex-local`, önce çalışma kopyasının dışında bağımsız bir marketplace hazırlar (`make stage-marketplace`). Claude Code 2.1.282, marketplace dizini kaybolduğunda yerel olarak kurulmuş bir eklentiyi artık yüklemez; bu yüzden çalışma kopyasının kendisi hiçbir zaman kaydedilmez. Her iki ana makinenin de üç paylaşılan Skill'in tamamını yüklediği gözlemlendi; [INSTALL.md](docs/INSTALL.md) dosyasına bakın.

## Güvenlik ve güven sınırları

- **Onaylı kapsam:** tam yollar ve argv kontrolleri; dizin dışına çıkma, sembolik bağlantılar, desteklenmeyen yüzeyler ve gizli bilgi taşıyan girdiler reddedilir.
- **Yalıtım:** Yerel oturumlar ve kontroller ayrı ad alanlarıyla ve ağsız Bubblewrap içinde çalışır; bir çalışma ağacı veya kopya sandbox değildir.
- **Kimlik bilgileri:** asla yazılmaz, günlüğe kaydedilmez veya sandbox'a verilmez; ağ geçidi bunları yukarı akışa ve yalnızca sağlayıcının ana makinesine ekler.
- **Sınırlar:** İstekler, oturumlar, eşzamanlılık ve süre katıdır; tokenlar ve tahmini maliyet istekler arasında uygulanır; maliyet tahmini sağlayıcının faturalama sınırı değildir.
- **İnsan yetkisi:** Uygunluk benimsemeden ayrıdır; onay incelenen farka ve güncel dosyalara bağlıdır.
- **Güvenli başarısızlık:** Kesintiye uğramış, eksik, değiştirilmiş veya doğrulanamayan kanıt asla iyileşmeye dönüşmez.

Tam [güvenlik modelini](docs/SECURITY.md) ve [mimariyi](docs/ARCHITECTURE.md) okuyun.

## Geliştirme ve doğrulama

```bash
make setup
make check
make test
make test-host
make docker-build docker-test
make dist verify-dist
make release-status
```

`setup`, Python 3.12 ve sabitlenmiş araçlarla `.venv` oluşturur; `check` sözdizimi, şema, rota, bağlantı, senaryo, Ruff ve Pyright kontrollerini çalıştırır; `test` çekirdek grubu yalıtılmış temiz bir kaynak kopyasında çalıştırır; `test-host` gerçek CLI'larla ücretsiz sadakat denemelerini çalıştırır; `dist` ve `verify-dist` wheel ile sdist'i oluşturur ve doğrular; `docker-build` ve `docker-test` bu wheel'den Linux çalışma alanı imajını oluşturur ve yalnızca Linux'ta çalışabilen sandbox testleri ile canlı yerel başlatma dahil her test grubunu imajın içinde çalıştırır.

**Bu teslimatın geliştirme ana makinesinde kaydedilenler (macOS arm64, Python 3.12.15):** çekirdek grup 221 çalıştırıldı, 212 geçti, 9 ortam kaynaklı atlandı; Claude Code 2.1.282 ve Codex 0.163.0-alpha.10.2 ile ana makine sadakati 6/6 (API anahtarı ve abonelik profilleri); `make test-all` 227 çalıştırıldı, 218 geçti, yalnızca Linux'ta çalışabilen 9 test atlandı; `make check` 14/14; ürün katmanında %85 kapsama (önceki revizyon). Linux çalışma alanı imajının içinde (Docker Desktop, arm64, Claude Code 2.1.292 ve Codex 0.163.0): `make docker-test` 228 çalıştırıldı, 228 geçti, 0 atlandı; Bubblewrap testleri, canlı yerel başlatma ve her iki gerçek CLI'nin her iki kimlik doğrulama modunda ağ geçidi üzerinden Bubblewrap içinde çalışması dahil; gönderilen örneğin `harness-docker evaluate` sonucu `improved`. Tam komutlar ve sınırlar [VERIFICATION.md](docs/VERIFICATION.md) dosyasındadır.

**Doğrulanmadı:** CI dışında desteklenen root olmayan bir Linux ana makinesinde canlı kabul, kimliği doğrulanmış sağlayıcı trafiği, herkese açık marketplace kurulumu ve yukarı akış kaynaklarının tam kökeni. Bunlar başarı değil, sürüm engelleridir.

## Dokümantasyon ve sürüm hazırlığı

| Belge | Amaç |
| --- | --- |
| [Kurulum](docs/INSTALL.md) | Çalışma zamanı, yerel ana makine kurulumu, eklenti kurulumu |
| [Mimari](docs/ARCHITECTURE.md) | Bileşenler, yerel veri akışı, kanıt |
| [Güvenlik](docs/SECURITY.md) | Sandbox, ağ geçidi, kimlik bilgileri, sınırlar, onay |
| [Doğrulama](docs/VERIFICATION.md) | Kaydedilen sonuçlar ve kanıtın sınırları |
| [Sürüm kontrol listesi](docs/RELEASE.md) | Açık kapılar ve gereken kabuller |
| [`release-status.json`](release-status.json) | Makine tarafından okunabilir sürüm durumu |

**Sonuç:** Harness artık Claude Code ve Codex harness'larının bağımsız doğrulamalı ve onaya bağlı benimsemeli, sandbox içinde ve bütçe sınırlı yerel iyileştirmesini uygular. Linux'ta ve kimlik doğrulamalı canlı kabuller kaydedilene kadar üretim için **ENGELLİ** durumdadır.
