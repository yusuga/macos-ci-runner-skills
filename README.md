# macos-ci-runner-skills

macOS 上の GitHub Actions self-hosted runner を構築・運用するための Agent Skills です。Codex での利用を前提にしており、一部の手順はチャットでの確認や macOS の管理者認証を想定しています。

| スキル | できること |
| --- | --- |
| [`setup-macos-ci-runner`](skills/setup-macos-ci-runner/SKILL.md) | CI 用の標準ユーザーを用意し、リポジトリに runner を登録して、ログイン時に起動するよう設定する |
| [`recover-macos-ci-runner`](skills/recover-macos-ci-runner/SKILL.md) | 既存 runner を診断し、消失した登録の再登録から CI 開始確認まで単独で行う |
| [`clear-macos-ci-runner-cache`](skills/clear-macos-ci-runner-cache/SKILL.md) | キャッシュの容量と削除候補を確認し、再生成できるものを削除する |
| [`remove-macos-ci-runner`](skills/remove-macos-ci-runner/SKILL.md) | runner の登録と自動起動を解除し、必要に応じて CI ユーザーとホームを整理する |

## Codex への導入

1. 使いたいスキルの `SKILL.md`、`references/`、`scripts/` を確認してから、このリポジトリをクローンするか GitHub の **Code → Download ZIP** から取得します。
2. `skills/` の下にある使いたいスキルを、付属ファイルごと Codex のスキル配置先にコピーします。標準のユーザー用配置先を使う場合、構築スキルは `~/.codex/skills/setup-macos-ci-runner/` に配置します。すでに同名のスキルがあれば、どの版を使うか確認してから入れ替えます。
3. runner を登録するリポジトリを Codex で開きます。最初は、たとえば「`$setup-macos-ci-runner` を使って、この Mac に runner を構築するための事前確認をしてください」と依頼できます。対象と変更内容を確認したら、構築を依頼します。

構築と登録解除は、リポジトリ単位で登録する runner と macOS の標準 CI ユーザーを対象としています。GitHub 側の操作には、対象リポジトリで必要な権限を持つアカウントを使います。macOS 側の権限や必要なツールは、各スキルの手順で確認します。同梱の Python ヘルパーは Python 3.9 以降の標準ライブラリを使います。

## キャッシュ削除の対象を追加する場合

通常のキャッシュの探索に加え、対応するディレクトリ構成を使うプロジェクトでは、CI ユーザーのホーム内にある warm state のルートを明示できます。設定方法と対象の決め方は [キャッシュ削除手順](skills/clear-macos-ci-runner-cache/references/cache-deletion.md) に記載しています。削除を依頼する前にプレビューで対象と保留理由を確認できます。

## 検証範囲

付属テストでは、公開フォルダからヘルパーを読み込み、模擬データで対象の照合やキャッシュの分類・保護を確認します。復旧補助のテストの一部では、一時ディレクトリの UNIX ソケットを使用します。

macOS の非 root ユーザーで、リポジトリのルートから実行します。

```sh
python3 -B -m unittest discover -s skills/setup-macos-ci-runner/scripts
python3 -B -m unittest discover -s skills/recover-macos-ci-runner/tests
python3 -B -m unittest discover -s skills/clear-macos-ci-runner-cache/tests
python3 -B -m unittest discover -s skills/remove-macos-ci-runner/tests
```

この公開版での runner の新規構築と実ジョブ、実 runner の復旧・キャッシュ削除・登録解除は、公開時点で未確認です。

## ライセンス

[MIT](LICENSE)
