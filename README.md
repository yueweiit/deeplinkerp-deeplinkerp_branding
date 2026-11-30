### DeeplinkERP Branding and Shared Customizations

DeeplinkERP 的品牌、导航和跨业务通用定制。目前包含四个库存明细页面、库存快照及标准物料移动单预填入口。

### 用户权限分配界面

`public/js/permission_editor.js` 通过 `hooks.py` 的 `doctype_js` 增强 User、Role Profile、Module Profile，
样式为 `public/css/permission_editor.css`。复用原生 RoleEditor、ModuleEditor 和保存流程，
提供业务分组、名称/用途搜索、只看已选；默认以两列名称列表展示，窄屏改为单列，原生 MultiCheck 的 CSS 分栏显式关闭，业务分组不跨列拆分。
角色职责、适用岗位、关键职责和模板来源，以及模块用途，统一放在名称或信息图标的原生 Bootstrap Tooltip 中；支持鼠标悬停、键盘聚焦和触屏点击。名称、信息图标和权限明细按钮共享一个活动提示，混合鼠标与键盘操作也只显示一个；Escape 统一关闭当前提示并取消待显示计时，无活动提示时继续沿用 Desk 的 Escape 行为。离开表单或重新生成复选框时释放旧 Tooltip，提示内容使用纯文本。
角色右侧的省略号按钮和原生名称点击可打开权限明细；顶部配置说明默认折叠，模板读取异常会展开显示，Administrator 的框架权限说明也默认展开。
共享实现按当前表单分别注册事件，确保排在对应原生脚本之后，避免首次打开顺序导致编辑器尚未创建时跳过增强；重复加载同一表单脚本不重复注册。
说明目录按内部角色/模块身份精确匹配；未知项显示“用途说明待补充”，不按名称猜测授权。
新增目录文案及动态分组键维护在 `translations/{en,zh,es}.csv`，使用 `Permission assignment` 翻译 context，避免覆盖其他页面的同名标签。

用户页显示当前角色、岗位模板、模块数量和模板来源，并链接原生 User Doctype Permissions 报表及 User Permission 列表。
报表查看保存后的权限；公司/仓库范围通过原生用户权限配置，模块勾选只影响导航入口，不能授予单据操作或代替数据权限。
Administrator 的访问能力由框架规则决定，页面单独说明其角色列表不能代表全部权限。

“预览并添加岗位模板”读取现有 Role Profile，将当前所有已选模板与候选模板的角色取并集，
展示新增、移除和保留角色，确认后显式等待原生 `populate_role_profile_roles` 请求，将结果同步到未保存表单。
应用时重新读取模板并核对当前用户、角色和模板选择；发生变化则刷新预览，需再次确认。
关闭预览会使当前结果失效并禁用确认，后续延迟的输入变更不再发起读取，已发出的响应也不再更新该预览或应用角色。
同步期间锁定角色编辑并显示处理中状态，成功后核对返回角色是否与预览一致；请求失败或结果不一致时，恢复本次操作前的角色、模板、未保存状态及子表身份，并保留错误弹窗。已有其他字段的未保存修改继续保留。
原生角色模板会替换单独分配的角色，模板修改还会影响其他使用者；页面明确提示此规则，保留原生模板锁定。
不自动创建岗位模板或授予专项能力。“销售生产放行操作员”须核对站点实际的 Sales Production Release Permission 绑定，
单据状态、公司范围和业务校验仍由对应服务判断。

模板来源通过 `frappe.xcall("frappe.client.get", ..., "GET")` 直接读取返回值，不使用会同步到 `locals` 的 `frappe.db.get_doc()`，因此不会覆盖同一浏览器会话内岗位模板的未保存草稿。沿用原生文档权限检查，并核对 Role Profile 角色表的字段级读取权限，避免把权限屏蔽的空表当成空模板；读取失败会清除旧来源并显示错误，预览失败不能应用。
搜索和分组沿用原有复选框及模型；批量全选按钮隐藏，避免筛选时同时修改看不见的项目。
无新增 DocType、数据库字段、自定义 API 或权限规则。源码生效需目标站点加载最新 App hooks 和静态资源。
验证入口：`node --test tests/permission-editor.test.js`；浏览器应覆盖隐藏选项保留、模板锁定、增减预览、过期预览、三语及窄屏。
已有 Playwright 环境及 Bench 构建资源时，可运行 `node tests/permission-editor.browser.mjs`；外部工具路径支持 `PLAYWRIGHT_MODULE`、`PLAYWRIGHT_CHROMIUM_EXECUTABLE`，产物目录支持 `PERMISSION_QA_OUTPUT`。该脚本使用合成传输和表单，加载真实 Frappe 请求封装、模型同步、`Form.call`、`ScriptManager`、原生编辑器、DocType 脚本和 Desk Escape 处理，不访问或写入站点。回归包括模板草稿保留、同步失败恢复、返回角色异常、鼠标/键盘混合提示、关闭后的延迟事件，以及三类表单全部六种首次打开顺序。取消预览用例先等待预期请求启动，最后统一恢复读取器并释放请求；页面动作和异步求值均有 10 秒超时，避免无期限挂起。

### 实时库存与物料操作

四个库存明细 Desk 页面统一展示 ERP `Bin.actual_qty` 实时库存和当前 Warehouse 库位编码。
四页默认通过 `filters.all_companies=1` 查看当前账号有权访问的所有公司库存；
先按原生 Company 查询权限取得公司，再按 Warehouse 查询权限取得这些公司的叶级仓库。
四页列表隐藏“公司”列，接口行数据及 Excel 保留所属公司；同一物料在不同公司/仓库的库存分行展示，不合并数量。
页面的“操作公司”只决定物料移动所属公司：其他公司行可查看，但需切换操作公司后才能勾选移动；
原生创建、提交及来源/目标仓库同公司校验继续生效。切换操作公司清空已选行，保留仓库和物料组等筛选，
不改变跨公司库存查询范围；旧单公司模式切换公司时仍清空仓库和物料组。
旧调用方不传 `all_companies` 时继续按传入公司查询；跨公司模式只读取实时 Bin，不使用某一公司的历史快照补行。
四页列表及分类 Excel 不展示参考库位、快照库位数量、库存差异、库存状态和快照日期，
每个物料仓库组仅占一行；页面也不提供参考库位/快照筛选或参考快照日期摘要。
接口保留快照数据及原有筛选参数以兼容既有调用方。
四页列表及分类 Excel 也不展示 DPCI、外部编码和原始标识/别名；这些辅助标识继续保存在 Item，
接口保留对应字段，关键词查询仍支持三项标识，供编码对照和既有集成使用。
半成品、成品和模具按各自根物料组及子组划分，物料页显示其余
库存物料，四页互不重叠。四页默认不勾选“只看有库存”，可查看零库存及未生成 Bin 的物料；勾选后只显示有库存的物料；
列表调用 `services.inventory_detail_service.get_inventory_detail_page`。
四页的“新建物料”统一调用原生 `frappe.new_doc("Item")`，与物料列表共用当前站点的快速录入控制器、字段配置及创建路由。联合安装 `custom_filters` 时，使用其双列弹窗与“字段设置”；取消快速录入的字段不会在库存入口重新出现，字段标签和权限沿用统一配置，不强制追加或改名。仅安装品牌 App 时继续使用原生 Item 新建流程，不补造字段；保存仍走原生 Item 校验。“库存入库”打开带操作公司的未保存 Material Receipt 库存单，明细由用户在原生表单填写。Stock Entry 表单中，标准入库的 `transfer_qty` 显示为“入库数量（库存单位）”，只读 `actual_qty` 显示为“目标仓过账时点库存”；改成其他用途时恢复原标签。该显示规则由本 App 提供，独立于 MES 集成；不改变原生库存计算与单据校验。
新建的 Material Receipt 表单提供“记录零数量入库”：全部明细必须明确填写数值 0、没有来源仓且有目标仓，才打开独立的 `Zero Receipt Confirmation`，带入公司、入库类型、确认日期时间、物料、目标仓，以及原明细已有的物料需求单和行号。手选需求单时仅在该物料对应唯一需求单行的情况下自动补齐行号；无物料需求单的明细需填写“来源说明”，所有记录均需填写零收货原因后才能保存或提交。确认单只记录收货事实，不创建 Stock Entry、库存流水或会计分录。正数入库仍须使用原生 Stock Entry。确认单要求 Stock Entry 的创建/提交权限；Frappe 按公司字段执行用户权限检查，服务端另校验物料/仓库读取权限、目标仓公司归属和物料需求单来源。新 DocType 需在目标站点迁移后使用。
“下级物料组”选项通过原生 `Item Group.get_list` 权限查询，在分类树区间内返回可读取分组；
物料页同时排除另外三类分组，不返回无权读取的分组名称。
半成品、成品和模具的“物料组”列及 Excel 显示各自分类根节点下面的直属产品分组，
如 `NFA1010 Fantasía/注塑 TPU-Inyección` 显示为 `NFA Fantasía 骑士FA`；支持更深层工序。
已直接属于产品分组的记录及物料库存明细页保持原组名。响应的 `item_group` 保留实际分组，
`display_item_group` 仅用于显示；缺少可读取的产品祖先时回退到实际组名，原筛选和库存定位不变。
半成品、成品列表和 Excel 在物料名称后展示“颜色”，复用 Item 的“规格”字段
`custom_specifications`，接口字段为 `color`；缺少该字段、无字段读取权限或值为空时留空。
这两页列表的“物料组”紧跟“颜色”，随后为仓库、库位、实时库存、BOM 用料状态和库存单位。
Excel 使用相同顺序，并在跨公司模式下于仓库前保留所属“公司”，用于识别导出记录的归属。
模具和物料库存明细页不展示颜色，不新增数据库字段，不从名称或变体属性猜测颜色。
叶级 Warehouse 名称符合“库位编码 + 父仓库名称”时，列表和 Excel 将父仓库与 ERP 库位分列展示；
库位编码仅识别含数字的英文字母、数字及分段连字符组合（如 `A-01`、`P04R01S`、`AG-B-E02`），
描述性或其他格式的前缀保留完整叶级仓库名，库位留空。库存定位仍使用叶级 Warehouse。
“仓库”筛选支持可访问公司的具体叶级仓库或父仓库；父仓库须有读取权限，只查询其下有权访问的
叶级仓库（包括多层子仓库），空父仓库返回空结果。列表及 Excel 导出沿用相同范围。
先在 SQL 中计数和分页物料仓库组；旧单公司模式继续读取当前页快照参考。导出按当前筛选条件逐页读取，
四页和旧快照导出共用 `Inventory Original Location Snapshot` 的原生 `export` 授权，
沿用本 App 已有库存功能角色配置；`Item`、`Bin`、`Warehouse` 仍须具有读取权限，
公司、物料及仓库的行级读取限制继续用于导出。此授权只允许导出库存报表，不授予基础表导出权限；
不要求派生库存汇总表 `Bin` 自身拥有 `export` 标志。导出超过 5000 行时使用流式 Excel，
每组仍只占一行；单次最多 100000 个物料仓库组、20 MB 文件。
旧 `get_inventory_location_detail` 和 `export_inventory_location_detail` 继续保留快照口径，供已有调用方使用。

四个库存明细页面的“BOM 用料状态”按当前页面有权查看的物料编码，在本站点任一公司已提交、
已启用 BOM 的直接 `BOM Item.item_code` 中查找：有匹配显示“已用于 BOM”，否则显示“未用于 BOM”。
列表筛选及 Excel 导出沿用同一口径。该状态与库位快照的“库存状态”独立，实时计算且不写入
物料、BOM 或库存单据；查询不向页面返回 BOM 编号或所属公司。跨公司出现仅说明有用料引用，
不代表该 BOM 已适用于当前公司生产。列表和导出响应以 `bom_usage_scope=all_companies` 标识此口径。
为兼容仍打开的旧页面，旧筛选值 `other_company` 按 `used` 处理，`unknown` 返回空结果；新页面只提供两项。

### 协作主线与线上基线

本应用独立仓库为 [yueweiit/deeplinkerp-deeplinkerp_branding](https://github.com/yueweiit/deeplinkerp-deeplinkerp_branding)，统一使用 **`main`**。采购、销售、库存页面及共享服务的修改，从 `main` 拉取并向 `main` 提交 PR，Frappe App 名保持 `deeplinkerp_branding`。
`codex/sales-order-prepayments` 等是历史开发分支，不作为同事后续上传代码的固定入口。

本次以服务器正在运行的 Branding 提交 `3ff92df60f67d1cd76e79e2d063bd44b71a8a410` 为应用代码基线，保留已验证的发布工具和 Git 历史。
其他应用分别使用独立仓库的 `main` 分支；CRM、财务和 OA 接口的提交位置见 [独立仓库与对接说明](docs/contributing/erp-branches.md)。原共享仓库及其历史标签继续保留用于追溯。
实际运行的各应用提交记录在 [PRODUCTION_BASELINE.json](PRODUCTION_BASELINE.json)。这是发布快照，主线后续提交不代表已自动部署。

### Installation

You can install this app using the [bench](https://github.com/frappe/bench) CLI:

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app --branch main deeplinkerp_branding https://github.com/yueweiit/deeplinkerp-deeplinkerp_branding.git
bench install-app deeplinkerp_branding
```

### 采购冲销适配兼容性

`services/purchase_native_repost.py` 的 `PINS` 校验原生库存重算和总账源码，随后校验实际函数身份。
`purchase_repost_boundary.before_execution` 在 HTTP 请求及后台任务入口安装适配器，版本不匹配也可能使
`/api/method/ping` 返回 417 和“采购冲销证据尚未完成”，不能仅凭该提示判断存在未完成冲销单据。

当前总账指纹对应 ERPNext 提交 `b0d56f2f48`：仅为 `make_reverse_gl_entries` 的冻结检查补齐凭证公司，
并明确传递 `adv_adj`，适配器包装的函数及接口未改变。发布时必须同时核对 ERPNext 与本 App 的实际源提交；
不可删除校验、直接采用未经审核的哈希或改写冲销记录来恢复访问。

开发 bench 中可运行不连接站点数据库的兼容性回归：

```bash
env/bin/python -m unittest deeplinkerp_branding.tests.test_purchase_native_repost_compatibility -v
```

该回归使用真实已安装原生模块，检查重复安装、捕获函数身份及未知源码/运行时函数变更拒绝；
不代替数据库、真实出库/冲销或生产 HTTP 验收。

### 标准表单行间新增

`public/js/form_grid_insert.js` 和同名 CSS 通过 `hooks.py` 的 Desk 公共资源加载，在标准表单允许新增的子表行下方提供“＋”。鼠标经过、键盘聚焦或触屏操作时可见；点击在该行之后插入，原行保留、后续序号顺延，新行自动进入编辑。底部原生 Add row 显示为“末尾新增”，继续使用原生追加逻辑。

行间插入复用 Frappe 子文档创建及 `<子表字段>_add` 事件，并等待事件完成。Journal Entry 的 `accounts` 新行借贷及本位币金额归零、科目和往来留空、汇率恢复初始值，摘要沿用所点击行；成本中心等维度保留原生默认规则。其他单据继续使用自己的新增事件和默认值。插入仅修改当前表单，保存、核对和记账仍走原流程。

权限、表格只读、静态行、禁止新增、选中行及正在保存状态继续生效；新增前等待当前输入的原生异步校验，重复点击合并为一次。分页按实际子文档位置定位；有本表筛选时插入后清除该筛选并提示，以免空行被隐藏。业务新增事件报错时撤回新建子行并恢复行号；如果新增已完成但页面显示失败，则保留并明确提示核对单据。弹窗、Web Form、报表以及期初余额等自定义表格不接入这项标准表单扩展。

在包含 Frappe/ERPNext 源码的开发 bench 中可执行 `node --test tests/form-grid-insert.test.js`，用真实原生排序和凭证新增处理器核对行序、金额、权限及异步边界。该测试不连接数据库；生产发布后仍需在目标站点确认界面资源和各业务自定义新增规则。

### 销售订单切换公司

销售订单草稿切换公司时，表头、物料行及税费行中确认属于其他公司的成本中心自动改为新公司的有效表头成本中心或默认成本中心；都不可用时清空旧值，继续由原生规则校验。新公司已有的手工选择保留，已提交/取消单据不调整。保存前也会等待校正完成，避免新增时预填的空白物料行保留原公司的成本中心。

入口为 `public/js/sales_order_company.js`，通过 `hooks.py:doctype_js` 加载，不依赖 CRM 集成开关。仅调整当前草稿表单，不更改公司设置、权限、服务端校验或历史数据；没有新增字段或迁移。查询返回期间再次切换公司、编辑成本中心、删除行或离开单据时，旧结果不覆盖当前选择。

回归：`node --test deeplinkerp_branding/tests/frontend/sales_order_company.test.js`。发布后清理目标站点缓存并重新加载销售订单表单；浏览器完整交互须在目标环境验收。

### 墨西哥费用支出

左侧主导航及首页提供“费用支出（MX）”入口，直接打开汇总运营支出、费用支出、采购支出多模板的 `mexico-expenses` 工作台，按费用承担子公司、类别和 MX 财务审批通过月份汇总，包含薪酬人事、三张标准报表、Excel 和数据核对。期间按业务时区自动计算，薪酬及报表默认包含财务已通过但整单仍在审批中的有效申请。来源结构、公司权限、确认失效及发布验收见[墨西哥费用支出](docs/mexico-expenses.md)。本地 `dev.localhost` 已迁移、构建并重算缓存，生产未部署；其他站点仍需正常迁移，定时同步默认关闭。

### 运营支出公司视图

`deeplinkerp_branding/services/operating_expenses.py` 从有权限读取的 `Operating Expense Source` 生成列表和公司视图。列表默认同时显示 ERP 法律公司与来源组织；OA 模式下来源组织是申请组织展示字段，不能据此自动确定承担费用的法人。归属状态和页面提示按当前公司映射实时判断，映射已移除或变更时，历史公司值保留供复核，但金额立即进入“归属待核对”组，不计入该公司；映射恢复后不再沿用旧复核标记。同步仅在来源版本、公司赋值或复核标记需要更新时写入缓存。系统管理员可在抽屉中通过现有 `save_source_company` 入口重新确认；服务端会重新读取来源并检查版本、公司权限及财务确认锁。已有财务确认时抽屉只提示人工核查，不提供必然被拒绝的公司保存控件。

公司视图按当前列表的公司、公司归属状态、申请日期等筛选统计，但不受“待办理”等快捷标签限制；每个公司和币种分别展示申请单数、申请金额与已核实的累计付款。未知或异常的付款余额不按零处理，部分已知金额仅标为“已知”，未确认归属单列。申请金额可能包含审批中或未通过的申请，付款金额也不代表 ERP 已入账费用；已入账费用应查原生总账。页头当前公司不会自动限制运营支出页，页面明确显示统计范围。`oa` 模式（兼容旧 `oa_cashier/cashier` 配置名）只读取 `operating_oa_source.py` 所定义的 2026 年中国区域及指定审批模板，不代表所有子公司或年度均已覆盖。

实现入口：`public/js/operating_expenses.js`、`public/js/operating_expense_drawer.js`、`services/operating_expense_contract.py`。回归入口：`tests/operating-expenses.test.js`、`tests/operating-expense-drawer.test.js`、`tests/test_operating_expense_contract.py`。运营列表和公司汇总沿用 `frappe.get_list` 的原生 DocType、Company 与字段权限；不新增数据库字段，不改变 OA/出纳同步或会计入账流程。

### Contributing

This app uses `pre-commit` for code formatting and linting. Please [install pre-commit](https://pre-commit.com/#installation) and enable it for this repository:

```bash
cd apps/deeplinkerp_branding
pre-commit install
```

Pre-commit is configured to use the following tools for checking and formatting your code:

- ruff
- eslint
- prettier
- pyupgrade
### CI

This app can use GitHub Actions for CI. The following workflows are configured:

- CI：在推送到 `main` 和创建 PR 时安装应用并运行测试。
- Linters: Runs [Frappe Semgrep Rules](https://github.com/frappe/semgrep-rules) and [pip-audit](https://pypi.org/project/pip-audit/) on every pull request.


### License

mit

运营支出已统一从 OA HTTP 接口读取审批、原始任务、部门及归档附件，设置页不再配置出纳密钥。旧出纳补充及付款接管请求已移除，缺少完整付款历史时保留待核对；现有付款、凭证及历史审计记录保留。采购仍使用独立的 `purchase_cashier_http.py` 客户端及原凭据存储。配置、身份兼容及待验证边界见 [运营来源接入](docs/operating-source-integration-20261006.md)。
