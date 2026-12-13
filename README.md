# Mod Overlay Audit

兩個模組都帶了 `palette.ini`。是同一份檔案，還是後裝的那個會蓋掉畫面效果？把**已解壓、對準同一個安裝根目錄**的模組資料夾，依預計的載入順序交給它：

```sh
dotnet run --project ModOverlayAudit.csproj -- examples/vanilla-tint examples/night-tint
```

範例會發現兩個交集：`effects/palette.ini` 位元組不同，後面的 night-tint 勝出；`ui/layout.ini` 位元組相同，可忽略。程式只掃描，不安裝、不解壓、不改遊戲。需要 .NET 8 SDK 或有 .NET 8 targeting pack 的更新 SDK。

- 依 Windows 常見的大小寫不敏感路徑比對；不是依檔名比對整棵樹。檔案大小相同仍會逐塊比內容，只讀取有交集的檔案內容。
- 檔案與目錄同名、同一層出現無法區分的大小寫別名，一律當衝突，不猜誰能蓋過誰。
- 輸入應為靜止的普通檔案與目錄；掃描途中遇到連結及 junction 不追蹤，而是列出「未掃描」。來源根目錄本身或其任何祖先為 link／reparse point（包含 junction／掛載點）時，整個命令拒絕該輸入、退出 2；請直接選擇實際解壓位置。支援一般散裝覆蓋，不模擬遊戲封包、外掛優先序或遊戲引擎的合併邏輯。[Windows 路徑大小寫規則](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file)。

**用在 CI：** 在模組路徑前面加 `--json`。退出碼 0＝沒有衝突（可有相同副本）；1＝有衝突；2＝掃描不完整或輸入無效。報告的 layer 從 1 起算，越後面優先序越高。測試：`python -m unittest discover -s tests -v`（Python 3.11+、.NET SDK）。

## 只放行已知、且勝出模組未改變的覆蓋

```sh
dotnet run --project ModOverlayAudit.csproj -- --json --expect-overwrites examples/expected-overwrites.json examples/vanilla-tint examples/night-tint
```

清單內容：

```json
[{ "path": "effects/palette.ini", "winner": "night-tint" }]
```

`path` 是安裝根目錄下的精確相對路徑，依 Windows 大小寫規則比對，不接受 glob 或 `..`。`winner` 是**相對清單檔所在目錄**的模組來源資料夾，也可用絕對路徑；不是 layer 編號。因此範例會放行 night-tint 的既有覆蓋（退出 0），反轉兩個輸入模組後則退出 1，即使勝出 layer 仍是 #2。

這次選擇預期覆蓋清單，是為了讓 CI 不必在「每次都因已知覆蓋失敗」與「忽略所有衝突」之間二選一。掃描與放行規則分開：報告保留全部交集及 `conflicts` 總數，另列 `expected_overwrites`、`unexpected_conflicts` 和 `unused_expected_overwrites`。清單只能放行內容不同的普通檔案覆蓋；相同副本、消失的路徑及勝出模組改變，都使規則成為未使用。檔案／目錄或大小寫歧義不能放行。

使用清單時，退出 0＝沒有未預期衝突、未使用規則或未掃描項目；1＝有未預期衝突或未使用規則；2＝掃描不完整或清單無效。這是對路徑與勝出模組的核准，不核准特定檔案版本或內容。測試涵蓋新增衝突、載入順序反轉、過期規則、無效清單與掃描前後內容不變，僅使用合成模組。

## 驗證來源路徑不會透過 junction 繞進其他目錄

```sh
python examples/linked_root_demo.py
```

Windows 上此例只在忽略的 `work/` 建立暫時合成資料與 junction，將 `linked/child` 當成模組根目錄。預期 `audit_exit=2`、訊息指出 linked root or ancestor，且合成檔案內容不變。範例程式驗證成功後本身退出 0，並清除暫時資料；不需遊戲或真實模組。

這次選擇來源祖先檢查，是因為原本只檢查根目錄本身的 reparse flag，`junction/child` 及更深子目錄會繞過限制。回歸測試先重現兩個子路徑誤退出 0，再確認根目錄、子目錄和更深子目錄都退出 2。普通來源與掃描中 junction 的原有行為仍分別驗證；一般 symbolic link 仍取決於 Windows 建立連結權限。

## 調整模組組合前，先看哪些資源換了來源

```sh
dotnet run --project ModOverlayAudit.csproj -- --json --compare-order examples/baseline-order.json examples/night-tint examples/vanilla-tint
```

`baseline-order.json` 是由前到後載入的來源目錄陣列，路徑相對該 JSON 所在目錄；本次順序則使用命令列位置參數。兩邊各需至少一個模組，會重新唯讀掃描兩個組合。範例把 vanilla-tint、night-tint 反轉，列出兩個 `winner_changed`：palette.ini 與 layout.ini 的來源都從 night-tint 換成 vanilla-tint。

這次選擇生效來源比較，是為了在調整載入順序前看到「原本生效、現在被覆蓋」的資源；不只比較原報告中的衝突交集，單一來源檔案的 added／removed 也會列出。路徑依 Windows 大小寫規則配對，來源以正規化絕對目錄識別；輸出 `before`／`after` 來源，缺失為 null。相同內容換來源也算變更；同一來源內的內容更新則不屬於此模式。

**比較模式退出碼：** 0＝生效來源相同；1＝有 added／removed／winner_changed；2＝掃描不完整、目錄缺失、路徑型態／大小寫有歧義或參數錯誤。普通檔案覆蓋本身不阻止比較；比較模式不能與 `--expect-overwrites` 混用，原有掃描模式的衝突閘門不變。測試以順序反轉、單來源增刪、相同順序、檔案／目錄衝突與 junction 驗證判定，並核對輸入內容不變。

## 不解壓，先檢查 ZIP 的目錄資訊

```sh
dotnet run --project ModOverlayAudit.csproj -- --json --zip mod.zip --max-unpacked-mib 512
python examples/zip_demo.py
```

選擇先檢查 ZIP 目錄，是為了在解壓前看見路徑逃逸與 Windows 路徑碰撞。此模式只讀 ZIP central directory，不讀取或解壓成員內容；範例只在 work/ 建立兩份合成 ZIP，clean 退出 0，包含上層路徑與大小寫別名的 unsafe 退出 1，再清理暫存資料。

檢查 rooted／磁碟／上層路徑、非法 Windows 元件與保留裝置名稱、大小寫不敏感的重複檔案、含隱含父目錄的 file/directory 衝突，以及 Unix symlink metadata。命名規則依據上方連結的 Microsoft 文件；文字輸出以 JSON 字串顯示 entry 路徑，避免控制字元改變終端畫面。宣告解壓總量預設最多 512 MiB，可用正整數 `--max-unpacked-mib` 調整，恰好達標可通過；1 MiB 為 1048576 bytes。為限制目錄檢查範圍，僅接受 1–10000 個 entry。

**ZIP 目錄預檢退出碼：** 0＝目錄 metadata 未發現上述問題；1＝發現問題；2＝檔案不可讀、格式錯誤、entry 數量超出範圍或參數錯誤。此模式獨立使用，不與目錄、預期覆蓋或順序比較混用。宣告大小與 metadata 不能證明成員資料完整；要比較同名檔案內容，使用下方的 ZIP 比較模式。已解壓目錄仍使用原入口。

測試用合成 ZIP 驗證上層路徑、保留名稱、大小寫別名、兩種 entry 順序的型態衝突、1 MiB 邊界、Unix link、壞檔，以及原始 ZIP 位元組與資料夾內容不變。

## 比較兩份 ZIP 的同名檔案

```sh
dotnet run --project ModOverlayAudit.csproj -- --json --compare-zips base.zip overlay.zip
python examples/zip_compare_demo.py
```

兩份 ZIP 先各自通過目錄預檢（可共用 `--max-unpacked-mib` 門檻），再以 Windows 大小寫規則配對同路徑。工具分塊讀取成員，不落地、不修改 ZIP；比對的是實際位元組，另外核對成員長度與 CRC-32。範例中 palette.ini 會被不同內容覆蓋，而 layout.ini 相同。

若兩邊分別把同一路徑用作檔案和目錄，回報 `file_directory`，並用結尾的 `/` 標明哪一側是目錄。目錄既可由 ZIP 明確宣告，也可由子檔案推得：例如 `menu` 和 `Menu/item.ini` 在 Windows 目標上不能共存。這類衝突不會被當成普通檔案覆蓋。

比較模式退出 0 表示共同路徑沒有衝突（也可能沒有共同路徑）；1 表示至少一筆 `overwrite` 或 `file_directory`；2 表示目錄、大小或讀出的成員資料無法驗證。沒有配對到另一個檔案的成員不讀 payload；只想看單份 ZIP 的目錄資訊時仍用 `--zip`。

### 同時列出單側資源

```sh
dotnet run --project ModOverlayAudit.csproj -- --json --compare-zips base.zip overlay.zip --show-unique
python examples/zip_compare_demo.py --show-unique
```

`--show-unique` 額外回報 `left_only` 和 `right_only`：只存在左邊（第一份 ZIP）或右邊（第二份 ZIP）的檔案，依 Windows 大小寫不敏感的路徑比對。清單不含目錄，也不把同路徑的檔案／目錄碰撞列為單側檔案。它只表示另一份 ZIP 沒有該路徑，不代表可以安裝；例如右側獨有的 `Menu/item.ini` 仍可能位於碰撞的父路徑下。這些檔案只查目錄資料，不讀內容；單側清單不影響退出碼，未指定時不新增 JSON 欄位。

### 在 CI 攔住非預期的新增或刪除

```sh
python examples/zip_compare_demo.py --file-set-demo
python examples/zip_compare_demo.py --file-set-demo --require-same-files
```

兩次都比較有相同內容的共同檔案，另有左側獨有的 `effects/old.ini` 和右側獨有的 `effects/new.ini`。第一個命令退出 0，第二個因檔案路徑集合不同退出 1；兩份報告的 `conflicts` 仍為 0，因為增刪不是覆蓋或型態碰撞。

`--require-same-files` 只與 `--compare-zips` 搭配，自動包含 `left_only` 和 `right_only`。只比較檔案路徑，大小寫按 Windows 規則判定，空目錄不納入；覆蓋、檔案／目錄碰撞與無法驗證的錯誤沿用原退出碼。兩份 ZIP 保持唯讀。

### 讓 CI 允許已計畫的版本增刪

```sh
python examples/zip_compare_demo.py --file-set-demo --expect-file-changes examples/zip-expected-removal.json
python examples/zip_compare_demo.py --file-set-demo --expect-file-changes examples/zip-expected-changes.json
```

`--expect-file-changes FILE` 需搭配 `--compare-zips`，不可與 `--require-same-files` 同用。JSON 必須恰有 `added` 和 `removed` 兩個字串陣列：右側獨有是新增，左側獨有是刪除。採合適的 Windows 相對檔案路徑，不區分大小寫，接受斜線或反斜線，不接受 glob、目錄及重複規則。

此模式要求清單與實際差異**完全一致**。第一個命令只列出舊檔刪除，仍因未列入的新增退出 1；第二個命令列齊兩項差異，退出 0。JSON 的 `file_changes` 分開回報非預期的差異與未發生的預期變動；清單吻合不代表內容衝突已解決，原有衝突仍會讓比較退出 1。

### 只放行清單中的 ZIP 內容覆蓋

```sh
python examples/zip_compare_demo.py --overwrite-demo --expect-zip-overwrites examples/zip-expected-overwrites.json
python examples/zip_compare_demo.py --expect-zip-overwrites examples/zip-expected-overwrites.json
```

`--expect-zip-overwrites FILE` 限 `--compare-zips` 使用；以 JSON 字串陣列列出 Windows 相對檔案路徑，不接受萬用字元或重複項目。每個列出的路徑都必須實際發生內容覆蓋，且不允許漏列的覆蓋。陣列只核准路徑，不鎖定內容；報告保留原始 `overlaps` 和 `conflicts`，另列 `overwrite_policy`。

第一個範例只有獲准的 palette.ini 變更，退出 0；第二個仍多一項檔案／目錄碰撞，因此退出 1。其他檢查（例如搭配的增刪清單、ZIP 內容無法驗證）不受核准影響，兩個 ZIP 均保持唯讀。

若要核准某一份內容，改用 JSON 物件，將每個路徑對應到**右側 ZIP 檔案解壓後的原始位元組**的 SHA-256（64 位十六進位）。比較時在原本的唯讀串流中一起計算，不將成員寫入磁碟。同一路徑換成不同內容，會列在 `overwrite_policy.digest_mismatches` 並退出 1；左側、增刪與檔案／目錄碰撞仍按各自規則處理。

```sh
python examples/zip_compare_demo.py --overwrite-demo --expect-zip-overwrites examples/zip-pinned-overwrites.json
python examples/zip_compare_demo.py --overwrite-demo --overlay-palette copper --expect-zip-overwrites examples/zip-pinned-overwrites.json
```

兩次的覆蓋路徑相同。第一個範例使用清單核准的內容，退出 0；第二個更換內容但保留清單，因摘要不符退出 1。

### 為指定 ZIP 成員計算摘要

```sh
dotnet run --project ModOverlayAudit.csproj -- --json --zip overlay.zip --zip-member-sha256 effects/palette.ini
python examples/zip_digest_demo.py
```

`--zip-member-sha256` 與 `--zip` 一起使用；每次接受一個相對檔案路徑，沿用 Windows 路徑比對。先檢查整個 ZIP 的中繼資料，再串流讀取指定成員的解壓後位元組，完成長度與 CRC-32 校驗後才輸出摘要。不寫入 ZIP 或核准清單，也不將成員展開到磁碟。未指定選項時，`--zip` 保持原本的中繼資料報告。

```sh
python examples/zip_digest_demo.py --batch
```

重複指定 `--zip-member-sha256 PATH` 可在一次檢查中處理多個成員。JSON 在單一成員時保持原格式，多成員則以 `archive` 和 `members` 陣列回報，陣列順序跟命令列一致。只要有一個成員不存在、是目錄、重複指定或無法驗證，就退出 2，不輸出部分摘要。

### 用已核准摘要擋下內容變更

```sh
python examples/zip_digest_demo.py --verify
```

用 `--zip ARCHIVE --expect-zip-member-sha256 PATH HEX` 對照事先核准的 SHA-256，HEX 為 64 位十六進位字元，不分大小寫。可重複指定多組，每組會回報 `expected_sha256`、實際 `sha256` 和 `matches`；全部符合退出 0，可驗證但內容不符退出 1。同一成員不能重複指定，且不能與 `--zip-member-sha256` 混用。成員缺失、ZIP 校驗失敗或參數錯誤退出 2，不輸出部分結果。檢查保持唯讀且不解壓落地。

可將**可信來源**執行 `--json --zip ARCHIVE --zip-member-sha256 PATH` 的單檔或多檔報告存成 UTF-8 JSON，再對待驗證的 ZIP 使用 `--zip ARCHIVE --expect-zip-digests FILE`。只用 `member` 和 `sha256` 核對，原報告的 `bytes`、`archive` 不作為核准條件。JSON 清單最多 4 MiB、10,000 個成員。重複路徑、混用其他摘要選項，或誤將驗證報告（含 `matches`）當核准清單，皆退出 2；部分內容不同退出 1，仍完整列出所有核對結果。此選項不檢查未列出的 ZIP 成員是否新增或移除。

```sh
python examples/zip_digest_demo.py --manifest
```

在 --expect-zip-digests 後加上 --require-exact-zip-members，可拒絕未列在清單中的檔案：摘要全符但多出檔案時退出 1，JSON 的 unexpected_members 會列出路徑。只比較檔案、不計目錄條目。缺少清單所列檔案仍退出 2；預設仍只核對清單內的檔案。

    python examples/zip_digest_demo.py --exact

檔名僅大小寫不同不算新增檔案（依 Windows 規則比對）；輸出保留 ZIP 內實際的路徑拼法。範例同時確認另一個真正多出的檔案仍被攔下。

但若同一 ZIP 同時含有 `dir/known.ini` 與 `DIR/KNOWN.INI`，即使內容相同，也不能任選其一。`--zip` 的 JSON 會在 `duplicate_path` 問題中以 `path` 和 `conflicts_with` 指出兩個路徑。完整清單核對時會退出 2，將衝突寫到標準錯誤，不輸出部分摘要。

## 接下來
用斜線和反斜線混用的 ZIP 重現路徑衝突，驗證訊息能區分兩筆原始檔名。
