# 道の駅だより

北海道・東北の道の駅と、祭り・イベント情報をまとめて見るスマホ向けWebアプリです。

## 中身

| 場所 | 内容 |
| --- | --- |
| `app/index.html` | アプリ本体（カレンダー・リスト・マップ・お気に入り） |
| `app/data/` | 集めたデータ（毎日自動で更新） |
| `collector/collect.py` | 情報を集めるスクリプト（Python 標準ライブラリのみ） |
| `.github/workflows/update.yml` | 毎朝6時に自動で集めて公開する設定 |

## 情報の取得元

- 道の駅の位置・地図：© OpenStreetMap contributors（[ODbL](https://www.openstreetmap.org/copyright)）
- 北海道：HOKKAIDO LOVE!（北海道観光振興機構）、北の道の駅（各駅のお知らせ）
- 青森：Amazing AOMORI
- 岩手：いわての旅（イベントAPI。リンクは事前の届け出が必要なため付けていない）
- 宮城：掲載に連絡が必要なため取得していません（道の駅の位置は OpenStreetMap）
- 秋田：個別ページへのリンクに申請が必要なため取得していません
- 山形：やまがたへの旅（リンクはトップページのみ）
- 福島：ふくしまの旅は robots.txt で自動取得が禁止されているため取得していません

## 集め方のルール

- robots.txt を毎回確認し、禁止されているページは取得しない
- 同じサイトへのアクセスは 1.2 秒以上あける。実行は1日1回
- 保存するのはイベント名・日にち・場所・元ページのURLだけ（説明文や写真は保存しない）
- 読んだページはキャッシュして、同じページを何度も取りに行かない

## 手元で動かす

```
python collector/collect.py
```

`app` フォルダをWebサーバーで開くと確認できます（例：`python -m http.server -d app`）。

## 無料で公開する（GitHub Pages）

1. GitHub に新しいリポジトリを作って、このフォルダをアップロードする
2. リポジトリの Settings → Pages → Source を「GitHub Actions」にする
3. Actions タブで「daily-update」を一度、「情報を集め直す」をオンにして手動で実行する
4. 表示されたURLを家族にLINEやQRコードで共有する（以後、毎朝6時に自動更新）
