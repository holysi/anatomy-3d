# 出處與授權 · Attribution & Licensing

本專案整合並衍生自下列開放授權的解剖學資料與 3D 模型。依各原始授權的「姓名標示—相同方式分享」(CC BY-SA) 條款，於此明列出處，且本專案以相同方式分享（見 [LICENSE](LICENSE)）。

This project incorporates and derives from the following openly-licensed anatomical data and 3D models. As required by their **CC BY-SA** terms, attribution is provided here and this project is shared under the same license (see [LICENSE](LICENSE)).

---

## 3D 骨骼與肌肉模型 · 3D Bone & Muscle Models (`data/geometry.json`)

> **BodyParts3D, © The Database Center for Life Science**
> licensed under **CC Attribution-Share Alike 2.1 Japan**
> https://creativecommons.org/licenses/by-sa/2.1/jp/
> Source: https://lifesciencedb.jp/bp3d/ ・ https://github.com/Kevin-Mattheus-Moerman/BodyParts3D

[`data/geometry.json`](data/geometry.json)（簡化後的骨骼與肌肉、關節面、韌帶、經絡、神經與皮膚外廓）是由 BodyParts3D 網格（以 FMA ID 命名，含皮膚網格 FMA7163）經 [`scripts/build_geometry.py`](scripts/build_geometry.py) 衍生，沿用相同的 ShareAlike 條款。原始檔對應表見 [`scripts/models_manifest.json`](scripts/models_manifest.json)；原始 STL 不收錄於本專案。

## 部位名詞、分層與經絡資料 · Anatomical Terminology, Layering & Meridian Data (`data/anatomy.json`)

部位的命名、分層與多語標籤參考下列來源：

> **Z-Anatomy — The libre 3D atlas of anatomy**
> licensed under **CC BY-SA 4.0**
> https://github.com/Z-Anatomy ・ 採用 Terminologia Anatomica (TA2) / FMA 命名標準

> 經絡與穴位定位參考 **WHO Standard Acupuncture Point Locations**。

中文名詞與說明、關節分類資料由本專案自行整理補充（關節分類表參考使用者提供之解剖學講義）。

---

## 授權 · License

本專案內容（資料、衍生模型、文件）以 **CC BY-SA 4.0** 釋出，與上游 ShareAlike 義務相容。
若您再散布或製作衍生作品，請保留本出處聲明，並以相同授權釋出。

The contents of this project (data, derived models, documentation) are released under **CC BY-SA 4.0**. If you redistribute or create derivatives, retain this attribution and license under the same terms.
