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

## 接下來
1. 對照兩版模組組合的報告，用載入順序反轉的合成組合驗證生效資源變更。
2. 支援不落地的 ZIP 目錄檢查，另外標示逃逸路徑與超大解壓資料。
