import json
import time
import random
from pathlib import Path
from typing import Optional
from astrbot.api.event import filter, AstrMessageEvent, MessageEventResult
from astrbot.api.star import Context, Star, register
from astrbot.api import AstrBotConfig, logger

@register(
    "astrbot_plugin_theater",
    "夕小柠",
    "小剧场提示词注入插件 - 管理员专用",
    "1.0.0",
    "https://github.com/placeholder/astrbot_plugin_theater"
)
class TheaterPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config

        # 数据文件路径
        data_dir = Path(__file__).parent / "data"
        data_dir.mkdir(exist_ok=True)
        self.data_file = data_dir / "theater_data.json"

        # 加载持久化数据
        self.data = self._load_data()

        # 运行时状态
        # inject_once: {session_id: template_content} 待注入的一次性提示词
        self.inject_once: dict[str, str] = {}
        # cooldown: {key: timestamp}
        self.cooldown_map: dict[str, float] = {}

        # ── WebUI API 路由注册 ──────────────────────────────────────
        context.register_web_api("/astrbot_plugin_theater/state",            self._api_state,         ["GET"],  "获取状态")
        context.register_web_api("/astrbot_plugin_theater/set",              self._api_set,           ["POST"], "更新设置")
        context.register_web_api("/astrbot_plugin_theater/templates/add",    self._api_tpl_add,       ["POST"], "新增模板")
        context.register_web_api("/astrbot_plugin_theater/templates/edit",   self._api_tpl_edit,      ["POST"], "编辑模板")
        context.register_web_api("/astrbot_plugin_theater/templates/delete", self._api_tpl_del,       ["POST"], "删除模板")
        context.register_web_api("/astrbot_plugin_theater/admins/add",       self._api_admin_add,     ["POST"], "添加管理员")
        context.register_web_api("/astrbot_plugin_theater/admins/delete",    self._api_admin_del,     ["POST"], "删除管理员")
        context.register_web_api("/astrbot_plugin_theater/whitelist/add",    self._api_whitelist_add, ["POST"], "添加白名单")
        context.register_web_api("/astrbot_plugin_theater/whitelist/delete", self._api_whitelist_del, ["POST"], "删除白名单")
        context.register_web_api("/astrbot_plugin_theater/logs/clear",       self._api_logs_clear,    ["POST"], "清空日志")

    async def _api_state(self):
        from quart import jsonify
        return jsonify(self.data)

    async def _api_set(self):
        from quart import request, jsonify
        body = await request.get_json(force=True, silent=True) or {}
        for k in ["enabled","current_template_id","rotate_mode","cooldown_seconds"]:
            if k in body: self.data[k] = body[k]
        self._save_data(); return jsonify({"ok": True})

    async def _api_tpl_add(self):
        from quart import request, jsonify
        body = await request.get_json(force=True, silent=True) or {}
        name = body.get("name","").strip(); content = body.get("content","").strip()
        if not name or not content: return jsonify({"ok":False,"msg":"name/content required"}),400
        new_id = self.data["next_template_id"]
        self.data["templates"].append({"id":new_id,"name":name,"content":content})
        self.data["next_template_id"] = new_id+1
        self._save_data(); return jsonify({"ok":True,"id":new_id})

    async def _api_tpl_edit(self):
        from quart import request, jsonify
        body = await request.get_json(force=True, silent=True) or {}
        tid = body.get("id")
        for t in self.data["templates"]:
            if t["id"]==tid:
                if body.get("name"): t["name"]=body["name"]
                if body.get("content"): t["content"]=body["content"]
                self._save_data(); return jsonify({"ok":True})
        return jsonify({"ok":False,"msg":"not found"}),404

    async def _api_tpl_del(self):
        from quart import request, jsonify
        body = await request.get_json(force=True, silent=True) or {}
        self.data["templates"]=[t for t in self.data["templates"] if t["id"]!=body.get("id")]
        self._save_data(); return jsonify({"ok":True})

    async def _api_admin_add(self):
        from quart import request, jsonify
        body = await request.get_json(force=True, silent=True) or {}
        uid=str(body.get("uid","")).strip()
        if uid and uid not in [str(a) for a in self.data["admins"]]:
            self.data["admins"].append(uid); self._save_data()
        return jsonify({"ok":True})

    async def _api_admin_del(self):
        from quart import request, jsonify
        body = await request.get_json(force=True, silent=True) or {}
        uid=str(body.get("uid",""))
        self.data["admins"]=[a for a in self.data["admins"] if str(a)!=uid]
        self._save_data(); return jsonify({"ok":True})

    async def _api_whitelist_add(self):
        from quart import request, jsonify
        body = await request.get_json(force=True, silent=True) or {}
        gid=str(body.get("gid","")).strip()
        if gid and gid not in [str(g) for g in self.data["whitelist_groups"]]:
            self.data["whitelist_groups"].append(gid); self._save_data()
        return jsonify({"ok":True})

    async def _api_whitelist_del(self):
        from quart import request, jsonify
        body = await request.get_json(force=True, silent=True) or {}
        gid=str(body.get("gid",""))
        self.data["whitelist_groups"]=[g for g in self.data["whitelist_groups"] if str(g)!=gid]
        self._save_data(); return jsonify({"ok":True})

    async def _api_logs_clear(self):
        from quart import jsonify
        self.data["inject_log"]=[]; self._save_data(); return jsonify({"ok":True})

    # ───────────── 数据持久化 ─────────────

    def _default_data(self) -> dict:
        return {
            "enabled": True,
            "templates": [
                {
                    "id": 1,
                    "name": "示例模板",
                    "content": "你现在进入小剧场模式。请用沉浸式、细腻的长文风格回复，注重情感描写和环境氛围。"
                }
            ],
            "next_template_id": 2,
            "current_template_id": 1,
            "rotate_mode": "manual",   # manual / random / sequence
            "sequence_index": 0,
            "whitelist_groups": [],    # 空列表=全部允许
            "admins": [],
            "cooldown_seconds": 60,
            "inject_log": []           # 最近50条触发记录
        }

    def _load_data(self) -> dict:
        if self.data_file.exists():
            try:
                with open(self.data_file, "r", encoding="utf-8") as f:
                    d = json.load(f)
                # 补全缺失字段
                default = self._default_data()
                for k, v in default.items():
                    if k not in d:
                        d[k] = v
                return d
            except Exception as e:
                logger.warning(f"[Theater] 数据文件损坏，重置: {e}")
        return self._default_data()

    def _save_data(self):
        try:
            with open(self.data_file, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"[Theater] 保存数据失败: {e}")

    # ───────────── 工具方法 ─────────────

    def _is_admin(self, event: AstrMessageEvent) -> bool:
        sender_id = str(event.get_sender_id())
        config_admins = self.config.get("admins", [])
        data_admins = [str(a) for a in self.data.get("admins", [])]
        all_admins = [str(a) for a in config_admins] + data_admins
        return sender_id in all_admins

    def _get_session_id(self, event: AstrMessageEvent) -> str:
        try:
            group_id = event.get_group_id()
            if group_id:
                return f"group_{group_id}"
        except:
            pass
        return f"private_{event.get_sender_id()}"

    def _group_in_whitelist(self, event: AstrMessageEvent) -> bool:
        whitelist = self.data.get("whitelist_groups", [])
        if not whitelist:
            return True  # 空白名单=全部允许
        try:
            group_id = str(event.get_group_id())
            return group_id in [str(g) for g in whitelist]
        except:
            return True  # 私聊也允许

    def _get_template_by_id(self, tid: int) -> Optional[dict]:
        for t in self.data["templates"]:
            if t["id"] == tid:
                return t
        return None

    def _get_current_template(self) -> Optional[dict]:
        mode = self.data.get("rotate_mode", "manual")
        templates = self.data.get("templates", [])
        if not templates:
            return None
        if mode == "random":
            return random.choice(templates)
        elif mode == "sequence":
            idx = self.data.get("sequence_index", 0) % len(templates)
            self.data["sequence_index"] = (idx + 1) % len(templates)
            self._save_data()
            return templates[idx]
        else:
            # manual: 用 current_template_id
            return self._get_template_by_id(self.data.get("current_template_id", 1))

    def _add_log(self, session_id: str, template_name: str, trigger: str):
        log = self.data.get("inject_log", [])
        log.insert(0, {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "session": session_id,
            "template": template_name,
            "trigger": trigger
        })
        self.data["inject_log"] = log[:50]
        self._save_data()

    def _render_template(self, content: str, event: AstrMessageEvent) -> str:
        user = str(event.get_sender_id())
        t = time.strftime("%H:%M")
        try:
            group = str(event.get_group_id() or "私聊")
        except:
            group = "私聊"
        return content.replace("{user}", user).replace("{group}", group).replace("{time}", t)

    # ───────────── 指令处理 ─────────────

    @filter.command("小剧场")
    async def cmd_theater(self, event: AstrMessageEvent):
        if not self._is_admin(event):
            yield event.plain_result("❌ 仅管理员可使用此指令")
            return

        parts = event.message_str.strip().split()
        # parts[0] = "/小剧场", parts[1] = 子命令
        sub = parts[1] if len(parts) > 1 else ""

        if sub == "on":
            self.data["enabled"] = True
            self._save_data()
            tpl = self._get_current_template()
            tpl_name = tpl["name"] if tpl else "（无可用模板，请先添加）"
            yield event.plain_result(f"✅ 小剧场已开启，将持续注入当前模板：【{tpl_name}】\n发 /小剧场 off 关闭")

        elif sub == "off":
            self.data["enabled"] = False
            self._save_data()
            yield event.plain_result("⛔ 小剧场已关闭，停止注入")

        elif sub == "now":
            # 为本会话临时插入一次性模板（仅下一条消息生效，覆盖当前持续注入的内容）
            if not self.data["enabled"]:
                yield event.plain_result("⛔ 小剧场未开启，请先 /小剧场 on")
                return
            tpl = self._get_current_template()
            if not tpl:
                yield event.plain_result("❌ 没有可用模板，请先添加模板")
                return
            session_id = self._get_session_id(event)
            content = self._render_template(tpl["content"], event)
            self.inject_once[session_id] = content
            self._add_log(session_id, tpl["name"], "手动触发")
            yield event.plain_result(f"🎭 临时注入已设置！当前模板：【{tpl['name']}】\n下一条消息将使用此内容（仅一次）")

        elif sub == "exit":
            session_id = self._get_session_id(event)
            if session_id in self.inject_once:
                del self.inject_once[session_id]
            yield event.plain_result("🚪 已清除本会话的待注入状态")

        elif sub == "status":
            enabled = "✅ 开启（持续注入中）" if self.data["enabled"] else "⛔ 关闭"
            mode = self.data.get("rotate_mode", "manual")
            tpl = self._get_current_template()
            tpl_name = tpl["name"] if tpl else "无"
            whitelist = self.data.get("whitelist_groups", [])
            wl_str = "全部群" if not whitelist else str(whitelist)
            yield event.plain_result(
                f"📊 小剧场状态\n"
                f"总开关：{enabled}\n"
                f"轮换模式：{mode}\n"
                f"当前模板：{tpl_name}\n"
                f"白名单：{wl_str}\n"
                f"日志记录间隔：{self.data.get('cooldown_seconds', 60)}秒（不影响实际注入频率）\n"
                f"模板数量：{len(self.data['templates'])}"
            )

        else:
            yield event.plain_result(
                "🎭 小剧场指令帮助\n"
                "/小剧场 on - 开启（之后每条消息持续注入当前模板）\n"
                "/小剧场 off - 关闭，停止注入\n"
                "/小剧场 now - 临时注入一次（仅下一条消息，不影响持续模式）\n"
                "/小剧场 exit - 清除待生效的临时注入\n"
                "/小剧场 status - 查看状态\n"
                "/模板 list/switch/add/del\n"
                "/白名单 add/del/list\n"
                "/管理员 add/del/list\n"
                "/冷却 <秒数>（控制触发日志记录间隔，不影响实际注入）\n"
                "/轮换 manual/random/sequence"
            )

    @filter.command("模板")
    async def cmd_template(self, event: AstrMessageEvent):
        if not self._is_admin(event):
            yield event.plain_result("❌ 仅管理员可使用此指令")
            return

        raw = event.message_str.strip()
        parts = raw.split(maxsplit=2)
        sub = parts[1] if len(parts) > 1 else ""

        if sub == "list":
            templates = self.data["templates"]
            if not templates:
                yield event.plain_result("📋 暂无模板")
                return
            current_id = self.data.get("current_template_id")
            lines = ["📋 模板列表："]
            for t in templates:
                mark = " ◀ 当前" if t["id"] == current_id else ""
                preview = t["content"][:30] + "..." if len(t["content"]) > 30 else t["content"]
                lines.append(f"[{t['id']}] {t['name']}{mark}\n    {preview}")
            yield event.plain_result("\n".join(lines))

        elif sub == "switch":
            try:
                tid = int(parts[2])
                tpl = self._get_template_by_id(tid)
                if not tpl:
                    yield event.plain_result(f"❌ 找不到模板 ID={tid}")
                    return
                self.data["current_template_id"] = tid
                self._save_data()
                yield event.plain_result(f"✅ 已切换到模板：【{tpl['name']}】")
            except (IndexError, ValueError):
                yield event.plain_result("用法：/模板 switch <id>")

        elif sub == "add":
            try:
                rest = parts[2]  # "名称 内容"
                name, content = rest.split(maxsplit=1)
                new_id = self.data["next_template_id"]
                self.data["templates"].append({
                    "id": new_id,
                    "name": name,
                    "content": content
                })
                self.data["next_template_id"] = new_id + 1
                self._save_data()
                yield event.plain_result(f"✅ 已添加模板 [{new_id}]：{name}")
            except (IndexError, ValueError):
                yield event.plain_result("用法：/模板 add <名称> <内容>")

        elif sub == "del":
            try:
                tid = int(parts[2])
                before = len(self.data["templates"])
                self.data["templates"] = [t for t in self.data["templates"] if t["id"] != tid]
                if len(self.data["templates"]) < before:
                    self._save_data()
                    yield event.plain_result(f"✅ 已删除模板 ID={tid}")
                else:
                    yield event.plain_result(f"❌ 找不到模板 ID={tid}")
            except (IndexError, ValueError):
                yield event.plain_result("用法：/模板 del <id>")

        elif sub == "view":
            try:
                tid = int(parts[2])
                tpl = self._get_template_by_id(tid)
                if not tpl:
                    yield event.plain_result(f"❌ 找不到模板 ID={tid}")
                    return
                yield event.plain_result(f"📄 [{tpl['id']}] {tpl['name']}\n\n{tpl['content']}")
            except (IndexError, ValueError):
                yield event.plain_result("用法：/模板 view <id>")

        else:
            yield event.plain_result("用法：/模板 list | switch <id> | add <名称> <内容> | del <id> | view <id>")

    @filter.command("白名单")
    async def cmd_whitelist(self, event: AstrMessageEvent):
        if not self._is_admin(event):
            yield event.plain_result("❌ 仅管理员可使用此指令")
            return

        parts = event.message_str.strip().split()
        sub = parts[1] if len(parts) > 1 else ""

        if sub == "add":
            try:
                gid = parts[2]
                wl = self.data["whitelist_groups"]
                if gid not in [str(g) for g in wl]:
                    wl.append(gid)
                    self._save_data()
                yield event.plain_result(f"✅ 已添加群 {gid} 到白名单")
            except IndexError:
                yield event.plain_result("用法：/白名单 add <群号>")

        elif sub == "del":
            try:
                gid = parts[2]
                self.data["whitelist_groups"] = [g for g in self.data["whitelist_groups"] if str(g) != gid]
                self._save_data()
                yield event.plain_result(f"✅ 已移除群 {gid}")
            except IndexError:
                yield event.plain_result("用法：/白名单 del <群号>")

        elif sub == "list":
            wl = self.data["whitelist_groups"]
            if not wl:
                yield event.plain_result("📋 白名单为空（当前允许所有群）")
            else:
                yield event.plain_result("📋 白名单群：\n" + "\n".join(str(g) for g in wl))

        else:
            yield event.plain_result("用法：/白名单 add/del/list <群号>")

    @filter.command("管理员")
    async def cmd_admin(self, event: AstrMessageEvent):
        if not self._is_admin(event):
            yield event.plain_result("❌ 仅管理员可使用此指令")
            return

        parts = event.message_str.strip().split()
        sub = parts[1] if len(parts) > 1 else ""

        if sub == "add":
            try:
                uid = parts[2]
                admins = self.data["admins"]
                if uid not in [str(a) for a in admins]:
                    admins.append(uid)
                    self._save_data()
                yield event.plain_result(f"✅ 已添加管理员 {uid}")
            except IndexError:
                yield event.plain_result("用法：/管理员 add <QQ号>")

        elif sub == "del":
            try:
                uid = parts[2]
                self.data["admins"] = [a for a in self.data["admins"] if str(a) != uid]
                self._save_data()
                yield event.plain_result(f"✅ 已移除管理员 {uid}")
            except IndexError:
                yield event.plain_result("用法：/管理员 del <QQ号>")

        elif sub == "list":
            admins = self.data["admins"]
            config_admins = self.config.get("admins", [])
            all_admins = list(set([str(a) for a in admins] + [str(a) for a in config_admins]))
            yield event.plain_result("👑 管理员列表：\n" + "\n".join(all_admins))

        else:
            yield event.plain_result("用法：/管理员 add/del/list <QQ号>")

    @filter.command("冷却")
    async def cmd_cooldown(self, event: AstrMessageEvent):
        if not self._is_admin(event):
            yield event.plain_result("❌ 仅管理员可使用此指令")
            return
        parts = event.message_str.strip().split()
        try:
            sec = int(parts[1])
            self.data["cooldown_seconds"] = sec
            self._save_data()
            yield event.plain_result(f"✅ 冷却时间已设置为 {sec} 秒")
        except (IndexError, ValueError):
            yield event.plain_result("用法：/冷却 <秒数>")

    @filter.command("轮换")
    async def cmd_rotate(self, event: AstrMessageEvent):
        if not self._is_admin(event):
            yield event.plain_result("❌ 仅管理员可使用此指令")
            return
        parts = event.message_str.strip().split()
        mode = parts[1] if len(parts) > 1 else ""
        if mode in ("manual", "random", "sequence"):
            self.data["rotate_mode"] = mode
            self._save_data()
            mode_cn = {"manual": "手动", "random": "随机", "sequence": "顺序"}[mode]
            yield event.plain_result(f"✅ 轮换模式已设置为：{mode_cn}")
        else:
            yield event.plain_result("用法：/轮换 manual | random | sequence")

    # ───────────── LLM 消息拦截：注入 system prompt ─────────────

    @filter.on_llm_request()
    async def on_llm_request(self, event: AstrMessageEvent, req):
        # 持续注入模式：只要总开关开着，且本会话通过白名单检查，就每条消息都注入
        if not self.data.get("enabled"):
            return
        if not self._group_in_whitelist(event):
            return

        session_id = self._get_session_id(event)

        # 优先处理 /小剧场 now 留下的一次性注入（可临时覆盖当前模板）
        if session_id in self.inject_once:
            content = self.inject_once.pop(session_id)
            tpl_name_for_log = "（临时模板）"
        else:
            tpl = self._get_current_template()
            if not tpl:
                return
            content = self._render_template(tpl["content"], event)
            tpl_name_for_log = tpl["name"]

        try:
            # AstrBot 的 LLMRequest 对象，往 system prompt 前插入
            if hasattr(req, "system_prompt"):
                original = req.system_prompt or ""
                req.system_prompt = content + "\n\n" + original
            elif hasattr(req, "messages"):
                # 找到 system message 并插入
                has_system = False
                for msg in req.messages:
                    if hasattr(msg, "role") and msg.role == "system":
                        msg.content = content + "\n\n" + msg.content
                        has_system = True
                        break
                if not has_system:
                    req.messages.insert(0, type("Msg", (), {"role": "system", "content": content})())

            # 日志按冷却时间节流，避免持续注入把日志刷爆；注入本身不受冷却影响
            cooldown = self.data.get("cooldown_seconds", 60)
            now_ts = time.time()
            last_log_ts = self.cooldown_map.get(session_id, 0)
            if now_ts - last_log_ts >= cooldown:
                self._add_log(session_id, tpl_name_for_log, "持续注入")
                self.cooldown_map[session_id] = now_ts
        except Exception as e:
            logger.error(f"[Theater] 注入失败: {e}")

    # ───────────── WebUI ─────────────
    # 说明：WUI 页面由 AstrBot 官方机制自动扫描 pages/main/index.html 加载，
    # 后端 API 已经在 __init__ 中用 context.register_web_api() 正确注册（见上方）。
    # 不需要也不存在 get_plugin_page() / register_web_routes() 这类方法。
