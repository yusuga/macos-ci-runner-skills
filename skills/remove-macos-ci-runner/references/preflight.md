# 読取り専用の事前検査 helper

Python 3.9 以上の標準ライブラリだけを使う。Python がなければ変更前に止まり、パッケージや Python を自動導入しない。スキル配置先を本人の信頼できる絶対パスへ確定し、`python3 -I -B /ABS/SKILL/scripts/preflight.py …` の形で実行する。CI 所有 script を管理者として起動しない。helper 自体は停止・削除・chmod・sudo・認証・API・書込みを実行しない。

終了コードは `0`: 記載範囲の一致、`1`: 不一致・非空・要確認、`2`: 入力・取得・解釈が不明。JSON の `stage/check/code` と、native 失敗時の `native_exit` を確認する。stdout を保存する際は終了コードにかかわらず結果を残す。取得失敗を不存在と解釈しない。`--help` 以外の通常出力・入力エラーは JSON。未知の入力、例外、native stderr 全文は出さない。snapshot の raw ACE とパス・identity は非秘密の作業記録として適切に保管する。

## Runner の限定照合

```sh
python3 -I -B /ABS/SKILL/scripts/preflight.py runner --manifest /ABS/runner-manifest.json
```

manifest は作業担当者が現在情報・過去の信頼できる記録・本人の承認範囲から確定する。CI 所有の `.runner` から期待値をそのまま採用して承認済みとしない。以下は形式例であり、名前・ID・UID・UUID・パス・host を実行先の値に置き換える。

```json
{
  "scope": "runner",
  "account": {
    "name": "ci_example",
    "uid": 600,
    "uuid": "12345678-1234-1234-1234-1234567890AB",
    "home": "/Users/ci_example"
  },
  "runner": {
    "root": "/Users/ci_example/runners/project",
    "id": 123,
    "name": "example-runner",
    "repository": "https://github.example/owner/repo"
  },
  "service": {
    "plist": "/Users/ci_example/Library/LaunchAgents/runner.plist",
    "label": "example.runner",
    "program": "/Users/ci_example/runners/project/runsvc.sh",
    "working_directory": "/Users/ci_example/runners/project"
  },
  "snapshots": {
    "root": {"device": 123, "inode": 456}
  },
  "approved_agents": []
}
```

`scope` は省略時 `runner`。`account` は必要な全4項目、`runner` は全4項目、`service` は全4項目を指定する。`snapshots` は任意で `home/root/plist` の既存記録の device/inode を追加できる。`approved_agents` は別途確認済みの追加 LaunchAgent の絶対パス配列。確認していない agent を検査通過だけのために追加しない。

pwd と Directory Services の UID/home/GeneratedUID、home/root/plist の型・所有 UID、`.runner` の BOM・型・必要3項目、plist の Label・Program または ProgramArguments の先頭・WorkingDirectory を照合する。Program が存在する場合はそれが実行ファイルとして優先される。追加の ProgramArguments や環境変数の内容は返さない。`program/working_directory` は plist との文字列一致であり、実行ファイルの署名や全引数・アクセス権の検証ではない。

全パス成分を `O_NOFOLLOW` と親 FD 相対で開き、通常ファイルは最大 1 MiB に制限して読み、read 前後と終了時に identity を再照合する。中間の symlink も拒否する。`/var` 等が symlink の実行先では、その実体の絶対パスを確定して入力する。補助ファイルがあるだけでは失敗させない。

探索範囲は root の直接の兄弟配置にある `.runner` の存在と plist の直接兄弟だけ。兄弟 `.runner` の内容や資格情報は読まない。追加配置・symlink・読取不能範囲は `other_runners/unconfirmed_agents/uninspected` に残す。兄弟探索だけの読取不能は `runner` scope の限定照合を妨げないが、`account` scope は要確認で止まる。対象そのものの取得失敗は保留する。どちらもアカウントの全用途不在・削除承認を証明しない。アカウント削除には手順本文の別用途調査が必要。

home/root/plist が消えている場合は `paths.*.state=not_applicable_missing` と `check=partial_resume_required`、終了 `1` を返す。存在するが別 identity の場合は不一致。これは正常終了を偽装せず、途中再開時に個別の現況照合へ渡す表示である。helper 全項目の成功を再開の必須条件にしない。アカウント自体が消えている場合も手順本文の途中再開に従う。

## ACL snapshot と除去候補の計算

```sh
python3 -I -B /ABS/SKILL/scripts/preflight.py acl-snapshot --path /ABS/ACL_TARGET
python3 -I -B /ABS/SKILL/scripts/preflight.py acl-plan --baseline /ABS/baseline.json --current /ABS/current.json --subject user:12345678-1234-1234-1234-1234567890AB
```

snapshot は path/owner/device/inode/type、`raw` ACE 配列、`canonical` ACE 配列を返す。`/bin/ls -lde` を指定 absolute path へ実行し、前後に pinned FD と全パス成分の inode/owner/mode/ctime を照合する。macOS の `ls -L -lde /dev/fd/N` は実体の ACE を欠落させるため使わない。ctime の変化も保留条件とし、検査中の差替え・復元を見逃さない。これは後続操作と同一トランザクションではなく、操作直前の再検査が必要。

principal は `user:name/group:name/user:UUID/group:UUID/bare UUID` を受け付ける。`/usr/bin/dsmemberutil` の名前→UUID、UUID→uid/gid、数値 uid/gid→UUID を照合する。everyone の UUID を固定しない。user/group の取り違え、未知名、未知文法、未知権限、未知 inheritance flag、重複権限トークンは不明として止まる。ACE は effect、permissions、flags、inherited を構造化する。権限と flag 内の順番だけを正規化し、ACE 配列の順番・重複数は維持する。

plan は baseline/current の identity と配列全体の意味的一致を確認し、両方の raw ACE を実行先 resolver で再解釈する。除去候補 subject は `user:UUID` を明示し、対象 ACE が一意の場合だけ現在の `index` と `expected_after` を返す。**subject の一致は除去許可ではない。** 構築時に追加した ACE だと分かる記録との一致を手順側で別途確認する。複数一致・権限差・他 ACE の順序差・個数差は保留する。

操作直前に snapshot/plan を取り直し、手順に従う承認済みの操作後、再 snapshot の `canonical` と保存した `expected_after` を完全一致で比較する。snapshot ファイル全体や `raw` の単なる文字列比較に置き換えない。既に除去済みなら保存した除去後配列と照合し、再除去しない。アカウント削除後に消去済み principal を再解決する必要はないため、必要な snapshot・比較・ACE 整理はアカウントがある間に完了する。

## 空の親ディレクトリ

```sh
python3 -I -B /ABS/SKILL/scripts/preflight.py parent --path /ABS/PARENT --uid 600 --device 123 --inode 456
```

実 directory・所有 UID・device/inode・全パスの symlink を検査する。空なら `0/empty=true`、非空なら `1/empty=false/action=retain`。いずれも helper は削除しない。空の確認後も別処理による追加があり得るため、承認済みの整理は専用 path への非再帰 `rmdir` 等、非空なら失敗する操作に限定する。親が消えていれば `missing_path` であり、途中再開の個別不在確認へ渡す。

## fixture 検証

スキルの信頼できる配置先で実行する。

```sh
python3 -I -B -m unittest discover -s /ABS/SKILL/tests -v
```

テストはシステムの一時ディレクトリ（`TMPDIR` で指定可能）に一意な検証用ディレクトリを作り、終了時に削除する。macOS の照会は模擬データで代替し、新規ユーザー・ACL 変更・停止・削除・API 呼出しは行わない。fixture 成功は実アカウント削除や全 Mac での E2E 成功を意味しない。
