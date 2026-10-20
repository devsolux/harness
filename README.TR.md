# Harness

**Modeli değil, sistemi optimize edin.**

Harness, kodlama agent'ınızın talimatlarında (`CLAUDE.md`, `AGENTS.md` ve Skill'ler)
yapılan bir değişikliğin, **Claude Code** veya **Codex CLI**'ın daha önce başarısız
olduğu kontrolleri güvenilir biçimde geçmesini sağlayıp sağlamadığını ölçer. Her aday,
onayladığınız testlere karşı bir sandbox içinde çalışır ve siz tam diff'i onaylayana
kadar projenize hiçbir şey ulaşmaz.

**Diller:** [English](README.md) · [Deutsch](README.DE.md) · **Türkçe**

**Sürüm:** 1.0.0 (yayımlanmadı) · **Çalışma ortamı:** Linux üzerinde Python 3.12 veya Docker üzerinden macOS · **Lisans:** [Apache-2.0](LICENSE)

> [!IMPORTANT]
> **Durum: özellikleri tamamlandı ve kapsamlı biçimde test edildi; henüz yayımlanmadı.** Yerel iyileştirme Claude Code ve Codex için uygulanmıştır. 250 otomatik test macOS'ta geçer (Linux çalışma alanı imajında 251), ubuntu-24.04 üzerindeki barındırılan CI gerçek Bubblewrap sandbox'ını çalıştırır ve wheel ile sdist her iki platformda bayt düzeyinde aynı oluşturulur. Gerçek sağlayıcıya karşı Claude Code ile yapılan canlı bir iyileştirme (bir Claude.ai aboneliği) bir test projesinin talimatlarını iyileştirdi ve macOS'ta `harness-docker` üzerinden benimsenip geri alındı (bir konteyner sürüm kanıtı değildir). Bir sürümden önce açık kalanlar: kaynak hakları incelemesi, desteklenen root olmayan bir Linux ana makinesinde kabul, Codex ile ve API anahtarı modunda gerçek bir sağlayıcıya karşı canlı çalıştırmalar, temiz ana makinelerde eklenti kurulumu ve herkese açık yayın. [Sürüm kapılarına](docs/RELEASE.md) ve [doğrulama kaydına](docs/VERIFICATION.md) bakın.

## Neden Harness

Model sabittir: Claude'u veya GPT'yi yeniden eğitemezsiniz. Kontrol ettiğiniz şey onu
çevreleyen sistemdir, yani agent'ınızın her oturumda yüklediği talimatlar ve Skill'ler.
Çoğu ekip bu sistemi sezgiyle değiştirir: bir kural ekler, bir iki kez dener, işe
yaramış gibi görünürse tutar. Bu kanıt anekdottur. Temel çizgisi olmayan tek bir
örnektir, CLI arada güncellenmiş olabilir ve kişisel hook'lar, MCP sunucuları ve
eklentiler sonucu etkiler. Hiçbir işe yaramayan kurallar kalır ve her satır her oturumda
yüklenir.

Harness böyle bir değişikliği kontrollü bir deneye dönüştürür. Değiştirilmemiş temel
çizgi ve bir aday, aynı sabitlenmiş ortamda aynı görevi tekrar tekrar çalıştırır ve her
çalıştırmanın ardından aynı deterministik kontroller gelir. Yanıt ya incelemeniz için
tam bir diff içeren kanıtlanmış bir iyileştirmedir ya da **No demonstrated improvement**
(kanıtlanmış iyileştirme yok).

### Harness ile ve Harness olmadan

| | Harness olmadan | Harness ile |
| --- | --- | --- |
| Kanıt | Bir iki elle deneme | Temel çizgiye karşı aday, tekrarlı, aynı kontroller |
| Model rastlantısallığı | Fark edilmez ("bu sefer çalıştı") | Tekrarlar uyuşmalıdır, aksi hâlde iddia yok |
| Ortam | Günlük kurulumunuz; CLI sürümü, hook'lar ve MCP sunucuları değişir | Sabitlenmiş CLI, boş yapılandırma, ağ yok |
| Güvenlik | Agent gerçek projenizde çalışır | Sandbox içinde özel bir kopya; benimseyene kadar projenize dokunulmaz |
| Model kullanımı | Sınırsız ve izlenmez | İstek, oturum, token ve süre için katı sınırlar |
| Hiçbir şey işe yaramazsa | Talimat dosyası yine de büyür | Hiçbir şey değişmez ve sonuç bunu söyler |
| Geri alma | Hatırlanırsa `git revert` | Gösterilen diff'e bağlı `harness rollback` |
| Geriye kalan | Etkisi bilinmeyen bir kural | Kanıtı olan bir kural ve onu tanımlayan test |

### Harness ne zaman değer

- **Değer:** bir testin yakalayabildiği tekrarlayan agent hataları için, bir ekibin
  paylaştığı talimat dosyaları için, uyulması gereken kurallar için ve haftada çok
  sayıda oturum bir çalıştırmanın maliyetini amorti ettiğinde.
- **Değmez:** agent görevi zaten çözüyorsa (iyileşecek bir şey yoktur, sonuç
  *No demonstrated improvement* olur), beklentiyi hiçbir deterministik kontrol ifade
  edemiyorsa, hata talimatlardan değil model yeteneğinden kaynaklanıyorsa veya tek
  seferlik görevlerde.

## Nasıl çalışır

```text
You: project + task + approved files + acceptance checks + limits
                           |
        Preflight: sandbox, trusted host CLI, limits, credential, checks
                           |
   Core: baseline -> Propose -> Probe -> Compose -> Select
                           |
   Native sessions (Claude Code or Codex CLI) in Bubblewrap, no network
                 |                                   |
     loopback forwarder  -->  provider gateway (holds the credential,
                              caps requests, meters tokens and cost)
                           |
   Independent validation: fresh baseline and candidate rollouts + approved checks
                           |
   Eligibility: improved / unchanged / regressed / indeterminate
                           |
   You review the exact diff -> explicit adoption -> safe rollback
```

1. **Ön kontrol (preflight)**, çalışan bir sandbox, güvenilir bir ana makine CLI'ı,
   eksiksiz sınırlar, bir kimlik bilgisi ve sandbox içinde çalışabilen kontroller
   olmadan başlamayı reddeder.
2. **Çekirdek.** Propose–Probe–Compose çekirdeği (`harness/core`) değiştirilmemiş temel
   çizgiyi çalıştırır, ana makinenin talimat düzenlemeleri önermesini sağlar, bunları
   dener ve birleştirir ve son bir aday seçer. `k=1` olduğunda bu seçim önemsizdir.
3. **Bağımsız doğrulama**, temel çizginin ve adayın taze, dönüşümlü çalıştırmalarını
   yürütür; her birinin ardından onaylı kontroller ağa kapalı bir sandbox içinde çalışır.
4. **Uygunluk.** Bir aday yalnızca onaylı her kontrol onun için geçtiğinde, temel
   çizginin en az bir başarısızlığı giderildiğinde, hiçbir şey gerilemediğinde ve
   tekrarlar uyuştuğunda uygundur. Aksi hâlde Harness **No demonstrated improvement**
   bildirir. Seçim hiçbir zaman iyileştirmenin kanıtı değildir.
5. **Benimseme** yalnızca size aittir: tam diff'i incelersiniz ve özetini (digest)
   terminalinize yazarsınız. Geri alma da aynı türden bir özete bağlıdır.

Çekirdek; öneri, deneme, birleştirme ve seçimden sorumludur. Ürün katmanı
(`harness/project`) kapsam doğrulaması, sandbox ve ağ geçidi, kanıt, uygunluk ve
benimsemeden sorumludur. Ne model ne de bir eklenti Skill'i harcamaya yetki verebilir,
kapsamı genişletebilir veya canlı projenizi değiştirebilir.

Desteklenen talimat yüzeyleri, listelediğiniz dosyalarla sınırlı olarak: Claude Code
için `CLAUDE.md` ve `.claude/skills/<name>/SKILL.md`; Codex için `AGENTS.md` ve
`.agents/skills/<name>/SKILL.md`.

## Model kullanımı ve sınırlar

### Modeli ne kullanır

Yalnızca `harness refine --allow-model-calls` model çağrısı yapar. Diğer tüm komutlar
(`login`, `doctor`, `demo`, `init`, `refine --dry-run`, `evaluate`, `inspect`, `diff`,
`adopt`, `rollback`, `recover`) hiç yapmaz. `harness-docker` bir komutu yalnızca Linux
çalışma alanı imajına iletir ve konteyner `login` ile model çağıran bir `refine`
dışında ağ almaz; bu nedenle başka hiçbir komut bir sağlayıcıya ulaşamaz.

### Bir çalıştırma ne kadar kullanır

Bir çalıştırma sabit sayıda yerel CLI oturumundan oluşur ve her oturum birden çok
sağlayıcı isteği yapabilir. `--k 1` ve iki doğrulama tekrarıyla bir çalıştırma için
11 oturum öngörülür (4 çekirdek çalıştırması, 3 öneri aşaması ve 4 doğrulama
çalıştırması); öneriler yeniden denenirse en fazla 20. Kuru çalıştırma (dry run),
yapılandırmanız için kesin oturum tahminini yazdırır. Token tahmini yapmaz: token
kullanımı projeye, göreve ve tur sayısına bağlıdır. `refine` sonucu kullanılan
tokenları bildirir ve çalıştırma kanıtı oturum başına ve istek başına kayıtları saklar.

### Uygulanan sınırlar

`harness init --native-model MODEL` bu varsayılanları yazar. Her çalıştırmadan önce
inceleyin; ilk çalıştırma için düşürün.

| Alan | Varsayılan | Anlamı |
| --- | --- | --- |
| `budget.max_wall_seconds` | 3600 | Tüm çalıştırma için katı süre sınırı |
| `budget.max_model_calls` | 400 | Sağlayıcı istekleri için katı üst sınır; ağ geçidi iletmeden önce sayar |
| `budget.max_concurrency` | 1 | Eşzamanlı yerel oturumlar için katı sınır |
| `native.max_sessions` | 16 | Yerel CLI oturumları için katı üst sınır |
| `native.session_timeout_seconds` | 900 | Her oturum için katı süre sınırı |
| `native.max_turns` | 40 | Her Claude Code oturumu için tur sınırı; her iki ana makine için istek tahminini boyutlandırır |
| `native.max_total_tokens` | 4.000.000 | Her istekten önce denetlenir; önbelleğe alınmış girdi tokenları da sayılır, bu yüzden bir çalıştırma sınırı yalnızca sürmekte olan istek kadar aşabilir |
| `budget.max_estimated_cost_usd` | 0 | Yalnızca `api_key` modunda: güncel token fiyatlarıyla birlikte sıfırdan farklı olmalıdır |

Maliyet sınırı, yapılandırdığınız fiyatlardan yapılan bir tahmindir; sağlayıcının
faturalama sınırı değildir.

`MODEL`, sağlayıcının tam model kimliğidir ve çalıştırmanın her oturumu onu kullanır;
`sonnet` gibi Claude Code takma adları reddedilir, çünkü Claude Code bunun yerine tam
kimliği isterdi. Modeli değiştirmek için yapılandırmadaki `native.model` değerini
(API anahtarıyla, o modelin fiyatlarıyla birlikte) düzenleyin ve önizlemeyi yeniden
çalıştırın.

### Abonelik veya API anahtarı

`native.auth_mode` ağ geçidinin nasıl kimlik doğrulayacağını seçer:

- **`subscription`** (`init`'in yazdığı varsayılan) Claude.ai (Pro, Max veya Team) ya da
  ChatGPT aboneliğinizi kullanır. Token başına fatura yoktur; bir çalıştırma
  aboneliğinizin kullanım penceresinden tüketir. Pencere bir çalıştırma sırasında
  biterse oturumlar başarısız olabilir veya zaman aşımına uğrayabilir ve çalıştırma
  sonuçsuz biter; bu yüzden taze bir pencere ve düşük sınırlarla başlayın.
- **`api_key`** sağlayıcı tarafından token başına faturalandırılır. Güncel token
  fiyatları ve sıfırdan farklı bir `budget.max_estimated_cost_usd` gerektirir; anahtar
  kendi terminalinizde kalır ve yapılandırmada yalnızca adıyla anılır, asla saklanmaz.

Sağlayıcılar otomasyon için genellikle API anahtarlarını önerir. Bir aboneliği
otomatikleştirmeden önce koşullarını okuyun;
[INSTALL.md](docs/INSTALL.md#sign-in-with-a-subscription) bunları özetler.

### `harness login` neden var

Harness ana makine CLI'ını, günlük oturum açma bilgilerinizi (macOS anahtar zinciri,
`~/.claude`, `~/.codex`) bilerek göremeyen yalıtılmış bir ortamda, gözetimsiz olarak
birçok kez başlatır; bir Docker konteyneri bunları hiç göremez. Bu nedenle yalnızca ağ
geçidinin tuttuğu, kendine ait kalıcı bir kimlik bilgisine ihtiyaç duyar.
`harness login` bunu her üreticinin resmî oturum açma akışıyla alır ve asla yazdırmaz:

```bash
harness login claude
harness login codex
```

- `harness login claude`, Anthropic'in betikler ve CI için belgelediği uzun ömürlü bir
  token olan `claude setup-token`'ı çalıştırır ve tokenı `0600` izinleriyle
  `~/.config/harness/claude-oauth-token` içinde saklar.
- `harness login codex`, `codex login --device-auth`'u çalıştırır; Codex kendi
  `auth.json` dosyasını `${CODEX_HOME:-~/.codex}` altına yazar, Harness onu yalnızca
  okur.

Oturum açma hiçbir model çağrısı yapmaz. `harness-docker` ile oturum açma bilgileri
`harness-auth` Docker biriminde (volume) tutulur. Bir çalıştırma sırasında sandbox
içindeki CLI yalnızca oturum başına geri alınabilir bir token alır; ağ geçidi bir
isteği sağlayıcıya iletirken gerçek kimlik bilgisini yerine koyar.

## Gereksinimler

- **Python 3.12.** Diğer sürümler desteklenmez.
- **Linux:** `harness doctor` denetimini geçen, çalışan bir **Bubblewrap** sandbox'ına
  sahip root olmayan bir hesap. Eksik yalıtım güvenli biçimde başarısız olur; güvensiz
  bir geri dönüş yolu yoktur.
- **macOS veya Bubblewrap'sız Linux:** **Linux çalışma alanı imajını** `harness-docker`
  ile çalıştırmak için Docker. Konteyner bir Linux ana makinesinin yerini tutar; içindeki
  Bubblewrap sandbox olmaya devam eder.
- **Yerel `refine`:** ana makine CLI'ının `/usr` veya `/opt` altında root sahipli bir
  sistem kurulumu (çalışma alanı imajı bir tane sağlar; `~/.local/bin` gibi kullanıcının
  yazabildiği kurulumlar reddedilir), bir abonelik oturumu veya API anahtarı ve
  incelenmiş bir `native` yapılandırma bölümü.
- Eklentiyi kurmak Python çalışma zamanını, bir ana makine CLI'ını veya kimlik
  bilgilerini **kurmaz**.

## Kurulum

### Linux

Wheel'i **güvenilir bir sürüm sağlama toplamına** karşı doğrulayın, ardından kendi
araç ortamına kurun (`pip install` ile bir Python 3.12 sanal ortamı da aynı şekilde
çalışır). `uv`, `harness` ve `harness-docker` komutlarını `~/.local/bin` içine koyar;
yeni bir terminal `command not found` bildirirse bir kez `uv tool update-shell`
çalıştırın ve yeni bir terminal açın:

```bash
sha256sum harness-1.0.0-py3-none-any.whl
uv tool install --python 3.12 ./harness-1.0.0-py3-none-any.whl
harness --version
harness doctor --json
harness demo --mode parallel --k 1 --json
```

`doctor` salt okunurdur ve yerel önkoşullar eksik olduğunda sıfırdan farklı bir durum
döndürür. Demo hiçbir model çağrısı yapmaz ve onu çağıran projeyi değiştirmez. Çalışma
zamanının zorunlu üçüncü taraf Python bağımlılığı yoktur.

### macOS: Linux çalışma alanı imajı

`evaluate`, yerel `refine` ve benimseme Linux sandbox'ına ihtiyaç duyar; bu yüzden
macOS'ta kurulu `harness` bunları reddeder. Aynı wheel, yerel bir Linux imajı oluşturan
ve çalıştıran `harness-docker` komutunu da kurar; checkout gerekmez. Docker Desktop
çalışırken:

```bash
harness-docker build
harness-docker doctor --json
harness-docker login claude   # veya: harness-docker login codex
```

`harness-docker build`, kurduğunuz Harness'tan ana makinenin mimarisi (arm64 veya amd64)
için `harness:1.0.0` oluşturur: kurulu her dosyayı kurucunun kaydına göre denetler,
wheel'i bu dosyalardan yeniden oluşturur ve onu digest ile sabitlenmiş Ubuntu 24.04
üzerine; sistem Bubblewrap'ı ve `prlimit` ile çalışma zamanının güvenilir yürütülebilir
dosya denetimlerini geçen, root sahipli Claude Code 2.1.292 ve Codex CLI 0.163.0
kurulumlarıyla birlikte kurar. Bu sabitlenmiş girdilerin dışında oluşturma yalnızca
Ubuntu'nun kendi paketlerini indirir; Harness'ın kendisi kurulumunuzdan gelir ve imaj
yerel olarak oluşturulur, asla yayımlanmaz. Her yükseltmeden sonra yeniden
çalıştırın: `harness-docker`, kurulu Harness'ı içermeyen bir imajı reddeder. Bir
checkout'ta `make docker-build` aynı imajı `dist/`'ten oluşturur.

`harness-docker` değiştirilmemiş `harness` komutunu bu imajda çalıştırır. Projeyi,
görevi, yapılandırmayı ve adayı gerçek mutlak yollarında bağlar (komut benimseme veya
geri yükleme yapmadıkça salt okunur), çalıştırma durumunu `harness-state` biriminde ve
oturum açma bilgilerini `harness-auth` biriminde tutar ve API anahtarlarını yalnızca
değişken adıyla iletir. Aşağıdaki her komutun önüne `harness` yerine `harness-docker`
yazın; `diff`, `adopt`, `rollback` ve `recover` ayrıca komuttan önce
`--mount /absolute/project` gerektirir (`diff` için `:ro` yeterlidir). Docker
daemon'ı ana makinede root'a eşdeğerdir. Ayrıntılar ve sorun giderme:
[INSTALL.md](docs/INSTALL.md#run-on-macos-or-without-bubblewrap-the-linux-workspace-image).

## Kullanım

### 1. Bir yapılandırma oluşturun ve inceleyin

```bash
harness init --project /absolute/project --host claude
harness init --project /absolute/project --host claude --native-model MODEL \
  --output /absolute/work/harness-config.json
```

İlk komut çevrimdışı bir yapılandırmayı **yazdırır**; ikincisi incelenebilir bir
`native` bölümü içeren yeni bir dosya yazar ve mevcut bir dosyanın üzerine asla yazmaz.
Her ikisi de projenin üst düzey `README.md` dosyasını ve `tests/` altındaki her dosyayı
girdi olarak önerir (test dosyalarını ayrıca `protected_paths` olarak) ve mevcut
olmayan her önerilen girdiyi `missing_paths` içinde listeler. Kontrollerinizin içe
aktardığı her kaynak dosyayı ekleyin; görevi, tam `input_paths`, `editable_paths` ve
`protected_paths` listelerini, kabul komutlarını, tekrarları ve her sınırı inceleyin.
Codex için `--host codex`, API anahtarı için `--auth-mode api_key` kullanın.

Yalnızca açıkça listelenen talimat dosyaları düzenlenebilir. Dizin girdileri, glob'lar,
sembolik bağlantılar, gizli bilgiler, hook'lar, MCP ayarları ve diğer ana makine
yapılandırmaları izin verilen yüzeyin dışındadır. Doğrulama komutları kabuk dizeleri
değil, **argüman dizileridir**.

### 2. Çalıştırmadan önizleyin

```bash
harness refine --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --mode parallel --k 1 --dry-run --json
```

Kuru çalıştırma kapsamı doğrular; oturum tahminini, uygulanan her sınırı ve bir
boyutlandırma özetini yazdırır; onaylı kontrolleri sandbox sözleşmesine karşı önizler
ve yerel hazırlık sorunlarını önerilerle listeler. **Hiçbir model çağrısı yapmaz,
hiçbir proje komutu çalıştırmaz ve durum yazmaz.**

### 3. Yerel iyileştirmeyi çalıştırın (açıkça yetkilendirilmiş)

```bash
harness refine --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --mode parallel --k 1 --allow-model-calls --json
```

`--allow-model-calls` olmadan bir anahtarı faturalandıran veya bir aboneliği tüketen
hiçbir şey çalışmaz. Varsayılan olmayan bir `native.upstream_base_url` ayrıca
`--allow-upstream HOST` gerektirir. Canlı projeye yazılmaz.

### 4. Mevcut bir adayı değerlendirin

```bash
harness evaluate --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --candidate-dir /absolute/work/candidate --json
```

`evaluate`, elinizdeki bir aday talimat ağacını yalnızca onaylı kontrolleri kullanarak
temel çizgiyle karşılaştırır. Agent'ı **çalıştırmaz** ve model çağrısı yapmaz; bu
nedenle dosyaların onları inceleyen kontrolleri karşılayıp karşılamadığını gösterir,
agent'ın onlarla nasıl davrandığını değil.

### 5. İnceleyin, benimseyin veya geri alın

```bash
harness inspect RUN_ID --json
harness diff RUN_ID --candidate candidate
harness adopt RUN_ID --candidate candidate
harness rollback ADOPTION_ID
```

Benimseme ve geri alma tam diff'i gösterir ve **tam özetini denetleyen terminale**
yazmanızı gerektirir. `--yes` anahtarı ve modelin verdiği bir yetki yoktur. Değişmiş
onaylı dosyalar benimsemeyi engeller; benimsenmiş dosyalardaki düzenlemeler geri almayı
engeller; ilgisiz proje dosyaları korunur. Durum varsayılan olarak
`${XDG_STATE_HOME:-~/.local/state}/harness` altındadır; seçtiğiniz bir `--state-dir`'i
tutarlı biçimde yeniden kullanın.

## Sınırlamalar

- **Çalıştırma agent'larının kabuğu yoktur.** Claude Code yalnızca `Read`, `Edit`,
  `Write`, `Glob`, `Grep` ve `Skill` ile çalışır. Codex'in kendi komut sandbox'ı
  Bubblewrap içinde başlayamaz, bu yüzden kabuk komutları güvenli biçimde başarısız
  olur. Komut çalıştırmayla ilgili talimatlar bir çalıştırmada denenemez; kabul
  kontrollerini Harness kendisi çalıştırır.
- **Çalıştırma başına bir görev.** Bir aday bir görev ve onun kontrolleri üzerinde
  doğrulanır, bir görev kümesi genelinde değil. Benimsenen bir değişikliğin ne kadar
  genelleştiğini inceleyin.
- **Yalnızca deterministik kontroller.** Hiçbir kontrolün ifade edemediğini Harness
  kanıtlayamaz. Bir iyileştirmenin mümkün olması için temel çizginin tekrarlanabilir
  biçimde başarısız olması gerekir.
- **Küçük örneklemler.** Uyuşan iki ila beş tekrar değişkenliği görünür kılar;
  istatistiksel kesinlik değildir. `k=1` olduğunda gerçek bir seçim yoktur.
- **Öneriler kontroller görülmeden yapılır**; bu, testin kendisine göre optimize
  etmeyi önlemek için bilinçli bir tasarımdır.
- **Ölçüm ortamı.** Sabitlenmiş CLI, boş yapılandırma ve MCP sunucularının, hook'ların
  ve eklentilerin yokluğu çalıştırmaları karşılaştırılabilir kılar, ancak günlük
  kurulumunuzdan farklıdır.
- **Üretici CLI davranışı.** Argüman profilleri ve oturum açma akışları Claude Code
  2.1.282 ve 2.1.292 ile Codex 0.163.0-alpha.10.2 ve 0.163.0 ile doğrulandı; diğer
  sürümler yeniden doğrulama gerektirir (`make test-host`, `make docker-probe-hosts`).

## Güvenlik modeli

- **Onaylı kapsam:** tam yollar ve argv kontrolleri; yol geçişi (traversal), sembolik
  bağlantılar, desteklenmeyen yüzeyler ve gizli bilgi içeren girdiler reddedilir.
- **Yalıtım:** yerel oturumlar ve kontroller ayrı ad alanlarıyla ve ağ olmadan
  Bubblewrap içinde çalışır; bir worktree veya kopya sandbox değildir.
- **Kimlik bilgileri:** asla sandbox'a, argv'ye, günlüklere veya kanıtlara yazılmaz; ağ
  geçidi bunları yukarı akışta ve yalnızca sağlayıcının ana makinesine ekler.
- **Sınırlar:** istekler, oturumlar, eşzamanlılık ve süre katıdır; tokenlar ve tahmini
  maliyet istekler arasında uygulanır.
- **İnsan yetkisi:** uygunluk benimsemeden ayrıdır; onay, incelenen diff'e ve güncel
  dosyalara bağlıdır.
- **Güvenli başarısızlık:** kesintiye uğramış, eksik, kurcalanmış veya doğrulanamayan
  kanıt asla bir iyileştirmeye dönüşmez.

Tam [güvenlik modelini](docs/SECURITY.md) ve [mimariyi](docs/ARCHITECTURE.md) okuyun.

## Claude Code ve Codex için eklenti

Eklenti, ana makineye özgü manifestlerle tek bir paylaşılan `setup` / `refine` /
`review` Skill yükü taşır. Kaynak deposu özeldir: eklenti, `v1.0.0` sürümü çalışma
zamanı wheel dosyasını ve `SHA256SUMS` dosyasını taşıyan ayrı ve herkese açık
[devsolux/harness-plugin](https://github.com/devsolux/harness-plugin) deposundan
yayımlanır. **Bunlar amaçlanan herkese açık kurulum komutlarıdır; herkese açık bir sürüm
yayımlanmadı veya doğrulanmadı:**

```bash
# Claude Code (doğrulanmış herkese açık bir sürümden sonra)
claude plugin marketplace add https://github.com/devsolux/harness-plugin
claude plugin install harness@devsolux-harness

# Codex CLI (doğrulanmış herkese açık bir sürümden sonra)
codex plugin marketplace add devsolux/harness-plugin
codex plugin add harness@devsolux-harness
```

`make public-plugin`, bu deponun içeriğini ve sürüm dosyalarını checkout dışına yazar
ve doğrular. Herkese açık depo yalnızca bir sürümle değişir: her sürüm içeriği
`make public-plugin-push` ile gönderir ve wheel dosyasını `make public-release` ile
yayımlar. Eklentinin Claude ile OpenAI eklenti dizinlerine gönderilmesi elle yapılan bir
adımdır; bkz. [RELEASE.md](docs/RELEASE.md#marketplace-publication).

Bir checkout'tan, `make install-claude-local` ve `make install-codex-local` önce
checkout dışında kendi kendine yeten bir marketplace hazırlar
(`make stage-marketplace`). Her iki ana makinenin de üç paylaşılan Skill'in tümünü
yüklediği gözlemlendi; bkz. [INSTALL.md](docs/INSTALL.md#test-the-plugin-from-this-checkout).

## Geliştirme

```bash
make setup
make check
make test-all
make test-host
make docker-build docker-test
make dist verify-dist
make release-status
```

`setup`, Python 3.12 ve sabitlenmiş araçlarla `.venv` oluşturur. `check` sözdizimi,
şema, rota, bağlantı, senaryo, kanıt yolu, ruff ve pyright denetimlerini çalıştırır.
`test-all` her test grubunu yalıtılmış temiz bir kaynak kopyasında, `test-host` ise
ücretsiz gerçek CLI sadakat yoklamalarını çalıştırır. `docker-test`, Linux'a özgü
sandbox testleri dahil her grubu Linux çalışma alanı imajında çalıştırır. `dist` ve
`verify-dist` wheel ve sdist'i oluşturur ve doğrular. Katkıda bulunanlar ve agent'lar
için kurallar [AGENTS.md](AGENTS.md) içindedir.

### Doğrulama durumu

| Denetim | Son kaydedilen sonuç |
| --- | --- |
| `make check` | 14/14 denetim geçti |
| `make test-all` (macOS arm64) | 250 çalıştı, 241 geçti, 9 Linux'a özgü atlandı |
| `make test-host` | 6/6 gerçek CLI sadakat yoklaması, iki ana makine ve iki kimlik doğrulama modu |
| `make docker-test` (Linux çalışma alanı imajı) | 251 çalıştı, 251 geçti, 0 atlandı |
| `harness-docker build` (kurulu wheel, macOS arm64) | İmaj oluşturuldu; etiket `make docker-build` ile aynı |
| Canlı Claude refine (Claude.ai aboneliği, `harness-docker`, macOS arm64) | `improved` ve uygun; yazılan özetle benimseme ve geri alma |
| Barındırılan CI (ubuntu-24.04) | Çalıştırma 39450442130: üç işin tümü geçti |

Kesin komutlar, sürümler ve sayılar [VERIFICATION.md](docs/VERIFICATION.md) içindedir.

## Dokümantasyon

| Belge | İçerik |
| --- | --- |
| [Kurulum](docs/INSTALL.md) | Çalışma zamanı, çalışma alanı imajı, oturum açma, eklenti kurulumu, bir çalıştırmayı yürütme |
| [Mimari](docs/ARCHITECTURE.md) | Bileşenler, yerel veri akışı, kanıt |
| [Güvenlik](docs/SECURITY.md) | Sandbox, ağ geçidi, kimlik bilgileri, sınırlar, onay |
| [Doğrulama](docs/VERIFICATION.md) | Kaydedilen sonuçlar ve kanıtın sınırları |
| [Sürüm kontrol listesi](docs/RELEASE.md) | Açık kapılar ve gereken kabul |
| [Değişiklik günlüğü](CHANGELOG.md) | Bu sürümdeki değişiklikler |
| [`release-status.json`](release-status.json) | Makine tarafından okunabilir sürüm durumu |

## Lisans

Harness, [Apache License 2.0](LICENSE) ile lisanslanmıştır.
