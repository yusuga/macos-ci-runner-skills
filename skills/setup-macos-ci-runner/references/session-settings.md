# CI ユーザーの password 要求設定の読み取り

## 採用する運用方針

「スクリーンセーバの開始後またはディスプレイがオフになった後にパスワードを要求」は、**通常の構築では現在値の読み取り・記録だけ**を行う。既存ユーザーは現在値、新規ユーザーは OS が設定した初期値を維持する。

ディスプレイ消灯の「しない」と password 要求の「しない」は別項目。ディスプレイ消灯、本体スリープ、password 要求の delay、実際の画面ロック、高速ユーザー切替も別々に記録する。GUI テストで問題が出たときは必要範囲を調査する。問題がない構築で、ロック無効化・表示時間の変更・比較実験を追加しない。

AC 接続時の本体 idle sleep 防止は引き続き設定対象。[構築手順](setup.md) の `pmset -c sleep 0` と電源別の変更前後確認に従う。display / disk / battery の値を一括変更しない。

## 読み取りの context

**UID/HOME が正しくても、対象 GUI の設定を読めるとは限らない。** 管理者からの `sudo -u CI_USER` は、UID を変えても管理者の audit/security session を保持し得る。`launchctl asuser CI_UID` は対象 bootstrap/security context を採用するが UID/GID/HOME は変更しない。両方の役割を区別する。

対象 OS の `/usr/sbin/sysadminctl -help` で status の使用法を確認する。CI の GUI ログインを確認した後、管理者のローカル Terminal から読み取り専用ヘルパーを呼ぶ例を示す。`CI_USER` は対象の短名、`CI_UID` と `CI_HOME` は `id` と `dscl` で照合した UID と home。`SCRIPTS` はこのスキルの `scripts` ディレクトリの絶対パス。`CI_PYTHON` は CI UID で実行可能と確認した Python 3.9 以降の実体の絶対パス。[構築手順](setup.md) と [CI の Python 確認方法](recovery-service.md) を参照する。

```bash
(
  cd / && /usr/bin/sudo /bin/launchctl asuser "$CI_UID" \
    /usr/bin/sudo -H -u "$CI_USER" /usr/bin/env -i \
    HOME="$CI_HOME" USER="$CI_USER" LOGNAME="$CI_USER" PATH=/usr/bin:/bin:/usr/sbin:/sbin \
    "$CI_PYTHON" -I -B - --expected-user "$CI_USER" < "$SCRIPTS/inspect_session.py"
)
```

スクリプトは管理者側で開き、stdin で CI UID に渡す。`--expected-user` は実行 UID を照合する。対象 GUI との対応は次の観測で確認する。

記録するもの:

- UID/EUID、HOME、audit auid/ASID、Security.SessionGetInfo の ID/属性、managerUID、時刻。
- 同じ実行で得た status の既知行・終了コード・parse 結果。不明・失敗はその理由。
- GUI の表示を人が確認したか、その対象と時刻。必要時の CI GUI Terminal との比較。

API rc が非0ならゼロ初期化された ID を観測として使わない。helper の出力は観測した実行 context と status の報告を記録し、対象 GUI の設定の確定を表す `targetVerified` は常に `false` とする。経路による差は実行先で確認する。

| 実行経路 | 確認する点 |
| --- | --- |
| 管理者の Terminal | 管理者側の UID・audit session・managerUID を比較元として扱う |
| `sudo -u` で CI UID に切替 | UID が変わり、auid・ASID・managerUID が管理者側のままの場合がある |
| `launchctl asuser` と CI UID への降格 | CI の GUI から起動した Terminal の観測と UID・audit/security session・managerUID を照合する |
| Runner のジョブ | `SessionCreate=true` の場合は別の security session になり得る。CI GUI の Terminal で別途確認する |

CLI が `immediate` を返しても、対象 GUI の設定、設定キーの有無、背景セッションの実ロックは個別に確認する。人が GUI で確認した値と異なるなら、対象 UID・実行 context・確認時刻に加え、「ディスプレイをオフにするまでの時間」と「その後にパスワードを求めるまでの時間」のどちらを見たかも確かめる。前面 console の情報や `IOConsoleLocked` から背景 CI の実ロックを推定しない。

読み取り不能・未知・GUI 不一致は観測結果にそのまま記録する。通常構築の完了条件は、GUI ログインと高速ユーザー切替後に、対象 Runner ID が `online` かつ `busy: false` と確認できること。

## 権限・秘密の扱い

管理者側で sudo 認証が必要ならローカルの非表示プロンプトを使い、チャット・引数・ファイル・ログへパスワードを保存しない。CI user の認証、Keychain 内容、環境全体を取得しない。status 読み取りだけのために CI password を取得しない。上記以外の設定変更・往復試験が将来明示依頼された場合も、通常構築へ混ぜず、その時点の元値・影響・復元方法を含む別計画として扱う。

## 構築の確認範囲

1. スキルの版・対象 file hash、Mac/repo、ユーザー新規/既存追加の別、変更前の設定を記録する。2経路を別ケースとして扱う。
2. AC 本体スリープ防止は対応機能・電源別現在値を確認し、必要な場合だけ変更して再取得する。適合済みなら無変更を記録する。
3. ディスプレイ消灯・password 要求は読み取り・記録する。既存の現在値または新規ユーザーの OS 初期値を維持する。
4. CI GUI login → logout せず FUS → 元チャット/管理者 auth で exact Runner ID online / busy=false を確認して構築完了。ユーザー設定の変更・復元試験、実 lock、代表job/GUI testは必須にしない。
5. GUI テストで問題がある場合は、source/入力/実行条件・display/password設定・実 lock 観測を分離して診断する。onlineだけでGUI test成功とはしない。
6. 読取不能の設定と、AC設定の変更未達を区別して残す。既存環境の事前検証を新ユーザー作成・登録・ログイン時自動起動の実績に拡大しない。

## 証拠の区別

| 観測 | 説明できる範囲 |
| --- | --- |
| status の既知行・終了コード | その process context からの報告。GUI値・実lockは別 |
| 人の GUI と CLI の一致 | その対象・時刻での設定値の対応 |
| exact Runner ID online / busy=false | 観測時点の接続・待機。実job/GUItest/長時間安定の証明ではない |
| 実 lock や GUI test | 別途操作・対象・条件に対応する原本が必要 |

## 根拠

- [Apple: パスワード要求設定](https://support.apple.com/guide/mac-help/mchlp2270/mac)
- [Apple: Root and Login Sessions](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPMultipleUsers/Concepts/SystemContexts.html)
- 実行先の `sysadminctl -help`、`man launchctl` の asuser、`man launchd.plist` の SessionCreate、SDK の `Security/AuthSession.h` と `bsm/audit.h`。実行先の版を確認する。
