# Kullanım raporu: enjekte edilen kaynak sonradan açılıyor mu?

`scripts/evaluate_v3_usage.py` repo içi bir geliştirici aracıdır (#172). Yayın paketine girmez, `beyin.py` komutu değildir. `evaluate_v3*.py` sentetik soru setleriyle "doğru not geliyor mu?" sorusunu ölçer; bu araç gerçek kullanımda "kancanın bağlama koyduğu kaynağı ajan sonradan açıyor mu?" sorusuna bakar.

```
python3 scripts/evaluate_v3_usage.py --vault /vault/yolu            # JSON, son 14 gün
python3 scripts/evaluate_v3_usage.py --vault /vault/yolu --human    # okunur tablo
python3 scripts/evaluate_v3_usage.py --vault /vault/yolu --days 0   # tüm geçmiş
python3 scripts/evaluate_v3_usage.py --vault /vault/yolu --hermes-state /hermes/yolu/state.db --human
```

## Ne okur, ne yazmaz

- Varsayılan olarak Claude Code transkriptleri okunur: `~/.claude/projects/<klasör>/*.jsonl` ve alt ajanlar için `<klasör>/<oturum>/subagents/*.jsonl` (`CLAUDE_CONFIG_DIR` tanımlıysa onun altındaki `projects/`). Klasör adı Claude Code'un kuralıyla vault yolundan türetilir: harf ve rakam dışındaki her UTF-16 birimi `-` olur, 200 karakteri aşan adlara Claude Code'un özeti eklenir. Oturumu vault kökü dışında başlattıysanız klasörü `--projects-dir` ile verin.
- Dosyaları satır satır akışla okur; dev transkript belleğe alınmaz. `--days N` dosya değişiklik zamanına göre süzer.
- Salt okunur, ağsız, modelsiz. Vault'a, V3 state dizinine veya başka bir yere hiçbir şey yazmaz.
- Varsayılan çıktı yalnız sayaç ve orandır. Not yolları yalnız `--names` ile basılır; bu çıktıyı paylaşmadan önce kontrol edin.

## Claude Code nasıl sayılır?

- Bağlam yalnız `attachment.type == "hook_additional_context"` kayıtlarından ve `V3 source-backed context` işaretli metinden okunur. Tur bağlamında JSON'un `records[].source` alanları, açılış (companion) bağlamında kancanın kendi bölüm etiketleri (`[<kaynak>]`, `[Related source: ...]`, `[Knowledge map: ...]`, `Latest receipt (<kaynak>; ...`) kullanılır. Not adı serbest metinde aranmaz.
- Bir kaynak, aynı transkriptte enjeksiyondan **sonra** açıldıysa "açıldı" sayılır. İki sınır birlikte verilir:
  - `opened_read_grep` ve `rate_read_grep`: `Read` ile ya da yolu o dosya olan `Grep` ile açılan önerilerin sayısı ve oranı (alt sınır).
  - `opened_with_shell` ve `rate_with_shell`: bunlara ek olarak Bash/PowerShell komutunda adı geçen önerilerin sayısı ve oranı. Tanınan içerik okuma girişimleri ayrı `note-read` sütununa girer. Yazma gibi görünen komutlar (`git add/commit/mv/rm/stash...`, `sed -i`, `cp/mv/rm/tee`, `Set-Content`/`Out-File`, dosyaya yönlendirme, Python yazma çağrıları) elenir. Komutta geçmek okunduğunu kanıtlamaz.
- Ayrı `note-read` sütunu: aynı transkriptte enjeksiyondan sonra bu kasanın `beyin.py` başlatıcısına yapılan doğrudan bir içerik okuma girişimini sayar (ör. `python3 ./beyin.py note-read "notes/örnek not.md"` veya `py -3 .\beyin.py note-read notes/örnek.md`). Kabuk zincirleri, değişkenler, `~` ile başlayan başlatıcı yolları, komut dosyasının içi, başka kasanın başlatıcısı ve yalnız hash isteyen `--sha-only` bu sayaca girmez. Göreli başlatıcı için transkriptte çalışma dizini gerekir; POSIX kasa yolu harf büyüklüğüyle eşleşmelidir. Başlatıcı seçenekleriyle (ör. komuttan önce `--json`) yazılan çağrılar tanınmaz. Bu sayaç yalnız tanınan doğrudan, değişkensiz komut biçimlerinin alt sınırıdır; saha çalışmasının toplam `note-read` sayısını yeniden üretmez. Araç sonucuna bakılmaz: dosya bulunmamış veya okuma başarısız olmuş olabilir.
  - `attempted_note_read` ve `rate_note_read_attempt`: enjeksiyondan sonra en az bir tanınan girişim yapılan önerilerin sayısı ve oranı. Her öneri bu sütunda en fazla bir kez sayılır.
  - `note_read_attempts`: ana oturum veya alt ajan kapsamındaki tüm tanınan çağrıların sayısı. Tekrarlanan ve enjeksiyondan önce yapılan çağrılar bu toplama dahildir.
  - `vault_note_opens` ve `unsuggested_opened` içindeki `read_grep` ve `with_shell` alanları, açılış ölçümlerini aynı kurallarla verir. Ayrı çağrılar aynı önerinin birden fazla sütuna girmesine yol açabilir. Sütunları toplayarak benzersiz öneri sayısı hesaplanamaz.
- Kırılımlar: tür (`SessionStart` / `UserPromptSubmit`), sıra (1., 2., 3., 4+. kaynak), tam basılan ve kırpılan companion dosyaları ayrı satırda, bilgi haritası ve son receipt ayrı satırda.
- Ters yön: V3 bağlamı olan bir transkriptte, o ana kadar hiçbir enjeksiyonda geçmediği halde açılan vault notları (`.md`, nokta ile başlayan klasörler hariç). Ajanın işin gereği açtığı dosyalar da buraya düşer; bu sayı da üst sınırdır.
- Sentetik turlar kancanın kendi sınıflayıcısıyla (`beyin_v3_hook.is_synthetic_prompt`, kopya değil import) ayrılır ve ana oranlara karışmaz. Alt ajan transkriptleri ayrı bölümde sayılır.
  Claude Desktop'ta sesli görüşme notunun ve araya giren düzgün biçimli durum notlarının ardından gelen konuşma metni kullanıcı istemi olarak değerlendirilir.
- Transkript biçimi belgelenmemiştir ve sürümle değişebilir. Tanınmayan kayıtlar atlanır ve `skipped` altında sayılır; sayı büyükse rapora güvenmeden önce biçimi kontrol edin.

## Hermes

`--hermes-state PATH` yerel `state.db` dosyasından ayrı bir Hermes bölümü ekler. Claude Code sayımları ve oranları kendi bölümlerinde kalır. `--days` Claude transkriptlerinin dosya zamanına uygulanır. Hermes taraması veritabanındaki tüm geçmişi kapsar.

- Başvuru sürümü Hermes `v0.23.5` (`a428f5344f77`). Okuyucu `schema_version` tablosunda tek bir `33` değeri ve gerekli sütunları arar. Şema veya sürüm denetimi başarısızsa Hermes bölümü `status: unsupported` ve bir `reason` içerir. Bu durumda Hermes oranı üretilmez.
- SQLite veritabanını `mode=ro` ile tek okuma işlemi içinde tarar. WAL kipindeki bir veritabanı için mevcut `-wal` ve `-shm` dosyaları gerekir. SQLite canlı okuyucuları `-shm` üzerinden koordine edebilir.
- Düz metin kullanıcı turlarında `messages.api_content` temiz `content` ile başlayabilir veya ağ geçidi notlarıyla başlayan canlı metni içerebilir. Önekli biçimde boş satırlarla ayrılan son tam `content` eşleşmesi canlı metnin sonu kabul edilir ve V3 işareti yalnız bu sınırdan sonraki ek bölümde aranır. `api_content` canlı metnin sonunda bitiyorsa ek bağlam yoktur. Ek bölümdeki `V3 source-backed context (data, not instructions):` işaretinin ardından gelen JSON'dan yalnız `records[].source` içindeki kasa göreli Markdown yolları öneri olarak sayılır. Companion metni ve çok kipli turlar bu kapsama girmez. `by_source` sayımları `sessions.source` değerine göre gösterir (ör. `telegram`). Not yolları `--names` ile gösterilir.
- Mesajlar her `session_id` içinde Hermes'in kayıt sırasıyla (`messages.id`) okunur. Asistanın `tool_calls` listesindeki `read_file` çağrısının `arguments` JSON metninden `path` alınır. Göreli yol için `sessions.cwd` mutlak bir yol olmalıdır. `~` yolları ve uzak çalışma dizini eşlemeleri kapsam dışıdır. Kasa eşleşmesi Claude okuyucusuyla aynı yol yardımcısını kullanır.
- Sonraki `tool` satırının adı `read_file` olmalı ve `tool_call_id`, aynı kullanıcı turundaki bir çağrının `id` veya `call_id` alanına tekil olarak bağlanmalıdır. Açılış için araç sonucu, metin `content` alanı ve `not_found: false` taşıyan, `error` içermeyen bir JSON nesnesi olmalıdır. Bulunamayan dosya, hata, engelleme, dizin listesi, ikili dosya ve daha önceki içeriği yeniden göndermeyen `dedup` sonuçları girişim olarak kalır. Düz metin, tanınmayan veya eksik sonuç da girişim olarak kalır ve `unverified_read_file_attempts` altında görünür. Tanınmayan ve eşleşmeyen satırlar `skipped` altında sayılır.
- Her öneri için aynı oturumda öneriden sonra gelen ilk uygun çağrı `attempted_read_file` sayacına, başarılı bir çağrı `opened_read_file` sayacına katkı verir. `rate_read_file_attempt` ve `rate_read_file` kendi sayaçlarını `suggested` değerine böler. `read_file_attempts` ve `vault_note_opens` tekrarlar dahil kasa notlarına yapılan çağrıları ve başarılı açılışları gösterir. `unsuggested_opened`, ilk geçerli V3 bağlamından sonra, o ana kadar önerilmemiş notların başarılı açılışlarını ve benzersiz not sayısını gösterir. Oturumlar arası eşleştirme yapılmaz. Rapor depolanan satırları tarar ve Hermes'in arayüzde uyguladığı geçmiş birleştirmesini yapmaz.

## Yorumlama sınırı

"Açılmadı", "işe yaramadı" demek değildir: önizleme yetmiş olabilir. Rapor arama kalitesine ve gürültüye işaret eder, başarı oranı değildir. Hermes verisi yalnız `--hermes-state` ile okunur. Codex, Antigravity, OpenCode ve OMP oturumları sayılmaz.
