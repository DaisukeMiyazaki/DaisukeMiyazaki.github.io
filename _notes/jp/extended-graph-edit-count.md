---
layout: note
date: 2026-12-14
title: "extended graphとedit countでグラフの重みを視覚化する"
lang: jp
permalink: /jp/notes/extended-graph-edit-count/
thumbnail: /assets/images/extended-graph-edit-count/Pasted%20image%2020261214185418.png
topics: [obsidian, pkm]
---

![](/assets/images/extended-graph-edit-count/Pasted%20image%2020261214185418.png)

もっとも編集し更新されたノートをグラフビューで等価に扱うことなく、編集されたノートに重みをつけて表示したかった。
今はmainブランチを自分で取り込まないと`Use for node color`が使えない。

```
git clone https://github.com/ElsaTam/obsidian-extended-graph
cd obsidian-extended-graph
npm install
npm run build
cp main.js styles.css manifest.json "$VAULT/.obsidian/plugins/extended-graph/"
```


https://mdaisuke.net/jp/2026/03/20/obsidian-edit-count/

薄い黄色から赤になるにつれて重みがグラデーションで表示されるようになった。もしかしたらグラフの背景で+αで何か表現できるかもしれない。
