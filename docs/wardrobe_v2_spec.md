# FVideo Studio「真·衣柜」v2 架构与实现指导书

> **用途**：交接给后续开发 Agent（Codex / GPT）直接落地的完整设计规格。
> **核心目标**：把当前只存「花花角色定妆图」的衣柜，升级为**多品类视觉资产库（角色图 / 服装 / 发型 / 首饰 / 手表 / 鞋子）+ 自由组合换装工作台**，同时 100% 兼容现有角色图、评分系统与视频生产流水线。

---

## 0. 开发铁律（严禁违背）

1. **100% 向后兼容**：
   - 不破坏 `assets_library/wardrobe.json` 现有结构（`basePortraitPath`、`mode`、`nextSequentialIndex`、`outfits`），现有 79 套已生成角色图零丢失、无需重新生成。
   - 不破坏 `workflows/wardrobe_quality.py` 评分与低于 60 分拦截逻辑。
   - 不破坏 `workflows/shihuaji_graph.py` 选穿搭与生视频参考图绑定逻辑（视频生成仍直接读取 `wardrobe.json` 中的角色定妆图）。
2. **微内核冻结**：`kernel/` 目录禁止写入任何衣柜或业务代码；新增后端逻辑放 `workflows/wardrobe_catalog.py` 与 `server/studio_api.py`。
3. **不要私自加未确认的硬规则**：换装提示词保持干净准确，只约束「锁定基准花花五官 + 严格按所选单品换装/配饰」以及已确认的视觉底线（**单手腕最多一只翡翠手镯，绝不与手表叠戴在同一只手腕**）。
4. **便携相对路径**：所有落盘到 `assets_library/*.json` 的路径统一存相对仓库根的路径（如 `assets_library/garments/taipei_20/01_xxx.png`），运行时动态拼绝对路径。

---

## 1. 资产分类与目录规范

### 1.1 六大分类（表驱动，未来可零成本继续加「包包 / 眼镜 / 帽子」）

| 分类 ID (`category`) | 中文名 | 用途说明 | 物理存储目录 | 搭配台选择方式 |
| :--- | :--- | :--- | :--- | :--- |
| `characters` | **角色图** | 花花成品定妆照（视频生成 `@图片1` 锚点，走 `wardrobe.json`） | `assets_library/wardrobe/` | 成品库（参与轮换与评分） |
| `garments` | **服装** | 衣服/裙子/套装单品图或平铺图 | `assets_library/garments/`（**原地纳管现有 `taipei_20` / `taipei_20_2` / `taipei_20_3`**） | 单选（或批量多选生成多套） |
| `hairstyles` | **发型** | 发型参考图 | `assets_library/wardrobe_items/hairstyles/` | 单选（可选） |
| `jewelry` | **首饰** | 翡翠手镯 / 吊坠 / 耳饰 / 项链 / 戒指等 | `assets_library/wardrobe_items/jewelry/` | 多选（可选，最多 3 件） |
| `watches` | **手表** | 腕表参考图 | `assets_library/wardrobe_items/watches/` | 单选（可选） |
| `shoes` | **鞋子** | 高跟鞋 / 乐福鞋 / 凉鞋等 | `assets_library/wardrobe_items/shoes/` | 单选（可选） |

> **关键设计**：单品目录统一通过常量 `WARDROBE_CATEGORIES` 驱动，以后新增 `bags`、`glasses` 等只需加一行配置，前端 Tab、后端 API、存储层自动支持。

### 1.2 数据文件拆分（零破坏现有 `wardrobe.json`）

1. **现有 `assets_library/wardrobe.json`（角色定妆图库）**
   - 保持原有字段不变；在每个 `outfit` 对象上仅增加**可选溯源字段** `recipe`（旧记录无此字段时默认为 `null`）：
   ```json
   {
     "id": "outfit_abc12345",
     "name": "暖燕麦真丝裙 · 低盘发 · 飘花手镯",
     "path": "assets_library/wardrobe/80_gen_seedream_5_5_xxxx.png",
     "filename": "80_gen_seedream_5_5_xxxx.png",
     "occasion": "展厅主理人出镜 / 日常探店",
     "generatedByModel": "Seedream 5.5",
     "sourceGarmentPath": "assets_library/garments/taipei_20_2/02_xxx.png",
     "recipe": {
       "garment_id": "grm_xxxx",
       "hairstyle_id": "hair_xxxx",
       "jewelry_ids": ["jwl_xxxx"],
       "watch_id": null,
       "shoe_id": null
     }
   }
   ```

2. **新增 `assets_library/wardrobe_catalog.json`（服装与配饰单品总库）**
   - 同步镜像写入 `workspace/fvideo_app/wardrobe_catalog.json`（与 `wardrobe.json` 双写策略一致）。
   ```json
   {
     "version": 1,
     "categories": ["garments", "hairstyles", "jewelry", "watches", "shoes"],
     "items": [
       {
         "id": "grm_a1b2c3d4",
         "category": "garments",
         "name": "暖燕麦色真丝羊毛极简V领直筒连衣裙",
         "path": "assets_library/garments/taipei_20_2/02_暖燕麦色真丝羊毛极简V领直筒连衣裙.png",
         "filename": "02_暖燕麦色真丝羊毛极简V领直筒连衣裙.png",
         "sha256": "e3b0c442...",
         "group": "taipei_20_2",
         "tags": ["连衣裙", "暖燕麦"],
         "note": "",
         "source": "imported",
         "created_at": "2026-12-08T05:00:00Z"
       }
     ]
   }
   ```

3. **首次启动自动纳管存量服装图**：
   - `assets_library/garments/` 下已有 `taipei_20/`、`taipei_20_2/`、`taipei_20_3/` 三个目录（共约 60 张现成服装 PNG）。
   - 后端加载 `wardrobe_catalog.json` 时，自动扫描 `assets_library/garments/**` 与 `assets_library/wardrobe_items/<category>/**`，把未入库的图片按 SHA-256 去重后自动登记进 `items`（保留原文件不移动，`group` 取子文件夹名，`name` 自动清洗去掉编号前缀如 `02_`）。

---

## 2. 后端模块与 API 规格

### 2.1 新建 `workflows/wardrobe_catalog.py`
纯 Python 确定性资产管理模块（无大模型硬编码），提供：
- `WARDROBE_ITEM_CATEGORIES = ("garments", "hairstyles", "jewelry", "watches", "shoes")`
- `CATEGORY_LABELS = {"garments": "服装", "hairstyles": "发型", "jewelry": "首饰", "watches": "手表", "shoes": "鞋子"}`
- `load_catalog(root: Path, *, auto_sync_disk: bool = True) -> dict[str, Any]`
  - 读取 `assets_library/wardrobe_catalog.json`；当 `auto_sync_disk=True` 时，扫描上述目录自动补齐未索引图片，清理指向不存在文件的僵尸条目（可选标记 `missing: true` 或过滤）。
- `save_catalog(root: Path, data: dict[str, Any]) -> dict[str, Any]`
  - 原子写（`.tmp` -> `replace`）到 `assets_library/wardrobe_catalog.json` 与 `workspace/fvideo_app/wardrobe_catalog.json`。
- `import_catalog_images(root: Path, category: str, file_paths: list[str], *, group: str = "", tags: list[str] | None = None, name_prefix: str = "") -> list[dict[str, Any]]`
  - 校验 `category` 合法、文件存在；计算 SHA-256，若同分类下已存在相同 SHA-256 则直接返回已有条目（幂等去重）；否则复制到对应目录并写入 `wardrobe_catalog.json`。
- `update_catalog_item(root: Path, item_id: str, *, name: str | None = None, group: str | None = None, tags: list[str] | None = None, note: str | None = None, category: str | None = None) -> dict[str, Any]`
- `delete_catalog_item(root: Path, item_id: str, *, delete_file: bool = False) -> bool`

### 2.2 新增 API 路由（挂载在 `server/studio_api.py` `/api/v1/studio` 下）

1. **`GET /api/v1/studio/wardrobe/catalog`**
   - 可选查询参数：`category`（为空返回全部分类）、`q`（按名称/分组/标签模糊过滤）。
   - 返回：`{"ok": true, "categories": [...], "counts": {"garments": 60, "hairstyles": 0, ...}, "items": [...]}`（每项附带 `abs_path` 方便 macOS App 直接加载缩略图）。
2. **`POST /api/v1/studio/wardrobe/catalog/import`**
   - Body：`{"category": "garments", "paths": ["/abs/a.png", ...], "group": "2026_summer", "tags": ["通勤"], "name_prefix": ""}`
   - 返回：`{"ok": true, "added": [...], "skipped_duplicates": 0, "items": [...]}`。
3. **`POST /api/v1/studio/wardrobe/catalog/split-grid`**
   - 复用现有 `split_image_grid`（FFmpeg / PIL 宫格切图），把切出来的每一格直接调用 `import_catalog_images` 入库到指定 `category`（如一次导入 9 宫格服装图或 4 宫格耳饰图，拆完直接变成衣柜单品！）。
   - Body：`{"category": "garments", "image_path": "...", "grid_count": 0, "layout": "auto", "trim_ratio": 0.02, "group": "...", "name_prefix": "..."}`
4. **`PATCH /api/v1/studio/wardrobe/catalog/{item_id}`**
   - 修改名称、分组、标签、备注或移动分类。
5. **`DELETE /api/v1/studio/wardrobe/catalog/{item_id}?delete_file=false`**
   - 从衣柜索引移除（默认保留磁盘原图避免误删，支持传 `delete_file=true` 彻底删除）。

### 2.3 升级组合换装生图（向后兼容 `POST /api/v1/studio/wardrobe/jobs` 与 `/wardrobe/generate`）

1. **扩展 `WardrobeGenerateItem`（`server/studio_api.py`）**：
   保留原有 `name` / `garment_path` / `outfit_desc`，新增全部可选字段：
   ```python
   class WardrobeGenerateItem(BaseModel):
       name: str = ""
       garment_path: str | None = None
       outfit_desc: str = ""
       hairstyle_path: str | None = None
       jewelry_paths: list[str] = Field(default_factory=list)
       watch_path: str | None = None
       shoe_path: str | None = None
       recipe: dict[str, Any] | None = None
   ```
2. **多单品参考图按顺序传入生图接口**：
   - 在 `_execute_wardrobe_generation` 中，构造有序参考图列表：
     - `@图片1` = `base_protagonist_path`（花花五官基准锚点，永远排第 1）
     - 依次追加非空且文件存在的：`garment_path`、`hairstyle_path`、`jewelry_paths[0..2]`、`watch_path`、`shoe_path`。
   - 同步把 `ref_image_paths` 传给 LibTV（Seedream 5.5）或 Flova，并在 `build_wardrobe_tryon_prompt()`（`workflows/shihuaji_assets.py`）中按实际绑定序号生成清晰绑定说明：
     - 例如：`@图片1 为主人公花花五官与气质锚点（严格保持同一张脸）；@图片2 为目标服装；@图片3 为目标发型；@图片4 为目标首饰；@图片5 为目标手表；@图片6 为目标鞋子。`
     - **腕部冲突护栏**：若同时存在 `watch_path` 与手镯类首饰，提示词显式写明「手表戴在右手腕、翡翠手镯单独戴在左手腕，单腕绝不叠戴」。
     - 若仅传了 `garment_path`（旧路径调用），保持与现有单图换装完全一致。
3. **落盘溯源**：
   - 生成成功后，在 `_append_outfit_to_wardrobe_json` 中一并保存 `recipe`（若前端传了单品 ID 配方），便于用户在角色图里反查原单品。

---

## 3. macOS App 前端改造规格

涉及文件：`macos/Sources/FVideoApp/Models.swift`、`EngineBridge.swift`、`ReferencePanel.swift`。

### 3.1 数据模型（`Models.swift`）
- 新增枚举：
  ```swift
  enum WardrobeAssetCategory: String, CaseIterable, Codable, Identifiable {
      case characters = "characters"   // 角色图（走现有 wardrobeOutfits）
      case garments = "garments"       // 服装
      case hairstyles = "hairstyles"   // 发型
      case jewelry = "jewelry"         // 首饰
      case watches = "watches"         // 手表
      case shoes = "shoes"             // 鞋子

      var id: String { rawValue }
      var displayName: String {
          switch self {
          case .characters: return "角色图"
          case .garments: return "服装"
          case .hairstyles: return "发型"
          case .jewelry: return "首饰"
          case .watches: return "手表"
          case .shoes: return "鞋子"
          }
      }
      var systemImage: String {
          switch self {
          case .characters: return "person.crop.rectangle.stack"
          case .garments: return "tshirt"
          case .hairstyles: return "comb"
          case .jewelry: return "sparkles"
          case .watches: return "applewatch"
          case .shoes: return "shoe"
          }
      }
  }
  ```
- 新增 `WardrobeCatalogItem: Identifiable, Codable, Equatable, Hashable`（`id`, `category`, `name`, `path`, `absPath`, `filename`, `group`, `tags`, `note`, `source`, `createdAt`）。
- 在 `WardrobeOutfit` 上增加可选 `var recipe: WardrobeRecipe? = nil`（全可选字段，旧 JSON 100% 兼容）。

### 3.2 状态与交互（`EngineBridge.swift`）
- 新增 `@Published var wardrobeCatalog: [WardrobeCatalogItem] = []`
- 新增搭配台选中状态：
  - `@Published var selectedGarmentIds: [String] = []`（支持多选，批量生成多套角色图！）
  - `@Published var selectedHairstyleId: String? = nil`
  - `@Published var selectedJewelryIds: [String] = []`（最多 3 件）
  - `@Published var selectedWatchId: String? = nil`
  - `@Published var selectedShoeId: String? = nil`
- 新增方法：
  - `loadWardrobeCatalog()`（在 `bootstrap()` 及打开衣柜弹窗时调用 `GET /api/v1/studio/wardrobe/catalog`）
  - `importWardrobeCatalogImages(category:paths:group:)`
  - `splitGridIntoWardrobeCatalog(category:imagePath:gridCount:group:namePrefix:)`
  - `renameWardrobeCatalogItem(id:name:group:tags:note:)`
  - `deleteWardrobeCatalogItem(id:deleteFile:)`
  - `generateOutfitsFromWardrobeCombo()`：把搭配台选中的服装（若选了 N 件服装，生成 N 个组合项；若未选服装但选了发型/首饰/手表/鞋子，则基于基准图生成 1 个改配饰/发型项）打包提交给现有 `POST /api/v1/studio/wardrobe/jobs`。

### 3.3 界面布局（`ReferencePanel.swift`）
1. **左侧摘要卡片（`WardrobePanelCard`）**：
   - 保持简洁：显示当前角色图数量 + 单品统计胶囊（如 `角色 79 · 服装 60 · 发型 0 · 首饰 0`），点击「打开衣柜」进入完整管理弹窗。
   - 「AI换装」标签单行显示。
2. **衣柜管理弹窗（`WardrobeManagerSheet`）**：
   - **顶部导航**：保留「衣柜资产」与「组合换装台」两大视图（或左侧边栏 6 分类 + 右下角常驻「当前搭配栏」条，用户边逛服装/发型/首饰边点选，底部直接点「生成花花角色图」，体验最顺手！）。
   - **「角色图」分类**：完全复用现有 `WardrobeListTabView`（含顺序/随机轮换、评分徽章、重生成、删除），在卡片详情增加可选「查看配方（所用服装/配饰）」标签。
     - 各行的评分和操作按钮按列对齐。可选操作留出列宽，尺寸和生图模型标签单行显示。
     - 服装适配度与脸还原度取较低分。低于 60 分禁用，60–79 分减少推荐，80 分及以上正常推荐。80 分及以下可以重生成。
   - **「服装 / 发型 / 首饰 / 手表 / 鞋子」5 个单品分类**：
     - 顶部工具栏：搜索框 + 分组筛选（如 `全部 / taipei_20 / taipei_20_2 / taipei_20_3`）+「导入图片（多选）」按钮 +「宫格拆图入库」按钮；
     - 网格卡片：高清缩略图 + 名称 + 分组小标 + 勾选「加入搭配」开关 + 右键/悬停操作（预览大图 / 改名 / 删除）；
     - 底部常驻「搭配组合条」：显示已选的 `服装(N)` / `发型` / `首饰(N)` / `手表` / `鞋子` 缩略图胶囊，附「清空搭配」与「去生成角色图」主按钮（点击直接带入组合换装台确认模型/清晰度/额外提示词并提交后台任务）。

---

## 4. 建议分阶段执行顺序（给 GPT）

1. **阶段 1（后端资产层 + 单测）**：
   - 新建 `workflows/wardrobe_catalog.py`，实现目录扫描自动纳管 `assets_library/garments/taipei_20*`、SHA-256 幂等导入、改名、删除与原子双写。
   - 新建 `tests/test_wardrobe_catalog.py` 验证自动纳管、去重、CRUD、分类校验。
2. **阶段 2（多参考图组合换装接口 + 单测）**：
   - 在 `workflows/shihuaji_assets.py` 升级 `build_wardrobe_tryon_prompt()` 支持多单品槽位与手表/手镯分腕护栏。
   - 在 `server/studio_api.py` 挂载 `/wardrobe/catalog*` 5 个接口并升级 `WardrobeGenerateItem` 与 `_execute_wardrobe_generation`。
   - 补充 API 集成测试，确保现有 `pytest` 全部通过。
3. **阶段 3（macOS App UI + 编译实测）**：
   - 更新 `Models.swift`、`EngineBridge.swift`、`ReferencePanel.swift`。
   - 用 **`bash scripts/build_macos_app.sh`**（自动选用 `MacOSX26.5.sdk`）编译 `FVideo.app`。
   - 重启 `127.0.0.1:18765`，验证 `/api/v1/studio/wardrobe/catalog` 自动扫描出 `taipei_20` / `taipei_20_2` / `taipei_20_3` 全部存量服装图。

---

## 5. 验收清单

- [ ] `GET /api/v1/studio/wardrobe/catalog` 启动即自动展示现有 `assets_library/garments/` 下约 60 张存量服装图，零手动迁移。
- [ ] 支持向 `garments` / `hairstyles` / `jewelry` / `watches` / `shoes` 任意分类导入单图、多图及宫格拆图入库，重复图片自动去重。
- [ ] 在衣柜中勾选「1 件服装 + 1 个发型 + 1 件首饰（可选手表/鞋子）」提交生成，能正确以 `@图片1..N` 多参考图生成新花花定妆照，自动入库 `wardrobe.json` 并写入 `recipe` 与触发质量评分。
- [ ] 现有 79 套角色图、评分拦截、轮换模式与视频生成链路 100% 回归通过：
  - `.venv-platform/bin/pytest -q tests/` 全部通过
  - `.venv-platform/bin/ruff check workflows/wardrobe_catalog.py server/studio_api.py tests/test_wardrobe_catalog.py` 通过
  - `bash scripts/build_macos_app.sh` 编译 `FVideo.app` 成功
