import json
import random
import re
import subprocess
import sys
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from . import generate, plan
from .build_library import compile_library, validate_links
from .catalog import COPY, VISUAL
from .engine import MARKETS, ROOT, _check, _intro, _select
from .visuals import video_prompt, visual_choice
from .styles import SIMPLIFY

LIBRARY = json.loads((ROOT / "library.json").read_text())
LINKS = json.loads((ROOT / "case_links.json").read_text())

EXAMPLE = json.loads((ROOT / "example.json").read_text())
SIMPLE = {"regions": ["新加坡"], "styles": ["手镯", "吊坠", "戒指"]}


class ShowroomTests(unittest.TestCase):
    def test_library(self):
        self.assertTrue(LIBRARY)
        self.assertEqual(validate_links(LIBRARY, LINKS, COPY, VISUAL), sorted(set(LIBRARY) - set(LINKS)))
        excluded = {
            "O22",
            "N20",
            "N21",
            "O32",
            "O37",
            "Z12",
            "N36",
            "N04",
            "N05",
            "N15",
            "N24",
            "N26",
            "N29",
            "N33",
        }
        self.assertFalse(set(LIBRARY) & excluded)
        self.assertNotIn("窗边", json.dumps([COPY, VISUAL], ensure_ascii=False))
        folder = ROOT.parent / "docs" / "锦蝉母题"
        self.assertEqual(compile_library(folder), LIBRARY)

    def test_opening_requires_a_connected_sentence_and_a_payoff(self):
        from .visuals import _lines
        from .wording import first_sentence, opening_issue

        good = "台湾发生了两件大事，第一件是拾花集珠宝的展厅开了，可以买到源头天然翡翠。"
        for prefix in ("姐姐你好，", "台湾姐姐。", "新加坡姐姐，", "台灣的姐姐們，", "大家好！", "台湾，", "台灣姐姐\n"):
            self.assertTrue(opening_issue(prefix + good))
        for empty in ("新加坡发生了一件大事！", "台湾今天有一件非常非常重要的事情我一定要告诉大家。", "我在新加坡买翡翠。"):
            self.assertTrue(opening_issue(empty))
        self.assertIsNone(opening_issue(good))
        self.assertEqual(first_sentence(good + "第二件是……"), good)
        self.assertEqual(_lines(good + "第二件事也和试戴有关。", 4)[0], good)
        for example in COPY.values():
            for locale in example["examples"].values():
                for role in ("host", "visitor"):
                    opening = locale[role].replace("{地}", "台灣")
                    self.assertEqual(first_sentence(opening), opening)
                    self.assertIsNone(opening_issue(opening), opening)

    def test_example(self):
        result = generate(EXAMPLE, seed=18)
        self.assertEqual(len(result), 10)
        self.assertEqual(Counter(x["role"] for x in result), {"host": 5, "visitor": 5})
        self.assertEqual(len({_intro(x["copywriting"]) for x in result}), 10)
        for region in EXAMPLE["regions"]:
            rows = [row for row in result if row["region"] == region]
            self.assertEqual(len(rows), 5)
            self.assertIn(sum(x["role"] == "host" for x in rows), [2, 3])
            for row in rows:
                self.assertEqual(set(row), {"region", "variant", "role", "copywriting"})
                self.assertTrue(all(s in row["copywriting"].translate(SIMPLIFY) for s in SIMPLE["styles"]))

    def test_distribution(self):
        for n in [1, 2, 3, 5, 10, 20]:
            for ratio in range(1, 10):
                jobs = plan(
                    dict(EXAMPLE, regions=list(MARKETS), variants_per_region=n, host_share_tenths=ratio),
                    seed=n,
                )
                self.assertEqual(len(jobs), n * 13)
                self.assertLessEqual(abs(10 * sum(t.role == "host" for t in jobs) - len(jobs) * ratio), 5)
                count = Counter(t.market for t in jobs if t.role == "host")
                self.assertLessEqual(max(count[m] for m in MARKETS) - min(count[m] for m in MARKETS), 1)
        self.assertEqual({plan(SIMPLE, seed=i)[0].role for i in range(12)}, {"visitor", "host"})

    def test_styles(self):
        job = plan(
            dict(SIMPLE, regions=["香港", "hk"], styles=["項鍊", "吊坠", "吊墜", "胸针／耳饰", "戒指"])
        )[0]
        self.assertEqual(job.products, ("吊坠", "胸针和耳饰", "戒指"))
        self.assertEqual(plan(dict(SIMPLE, styles=["项链"]))[0].styles, (("吊坠", "项链"),))
        for label in ["耳坠", "胸针", "耳饰", "耳钉"]:
            self.assertEqual(plan(dict(SIMPLE, styles=[label]))[0].styles, (("耳饰胸针", label),))

    def test_aliases_share_one_category_index(self):
        from .styles import find_styles

        labels = ["項鏈", "葫蘆", "耳環", "胸針", "手鍊"]
        job = plan({"regions": ["台灣"], "styles": labels})[0]
        self.assertEqual(job.products, ("项链", "葫芦", "耳环", "胸针", "手链"))
        self.assertEqual(find_styles("、".join(labels)), ["吊坠", "耳饰胸针", "手链"])
        self.assertEqual(find_styles("项链和耳钉"), ["吊坠", "耳饰胸针"])

    def test_model_review_is_atomic_across_groups(self):
        calls = []
        intros = [v["examples"]["zh"]["visitor"].replace("{地}", "新加坡") for v in list(COPY.values())[:6]]

        def fake(prompt, count):
            calls.append(prompt)
            which = range(5) if count == 5 else [0 if len(calls) == 2 else 5]
            return [intros[i] + "拾花集珠宝的手镯、吊坠和戒指都想试。" for i in which]

        rows = generate(dict(SIMPLE, variants_per_region=6), writer=fake, seed=12)
        self.assertEqual(len(calls), 3)
        self.assertIn("同批文案重复", calls[2])
        self.assertEqual([_intro(r["copywriting"]) for r in rows], [_intro(i) for i in intros])

    def test_old_inputs(self):
        old = {
            "count": 8,
            "skeleton_mode": "random",
            "skeleton_pool": ["S03"],
            "template_id": "abc",
            "model_id": "vid",
            "direct_load_taiwan_template": True,
            "opening_shot": "TEST",
            "two_stage_copy": False,
            "ratio": "9:16",
        }
        self.assertEqual(generate(EXAMPLE, seed=3), generate({**EXAMPLE, **old}, seed=3))

    def test_incorrect_inputs(self):
        for extra in [
            {"regions": []},
            {"styles": ["原石"]},
            {"styles": []},
            {"host_share_tenths": 0},
            {"host_share_tenths": 10},
            {"variants_per_region": 21},
            {"variants_per_region": True},
            {"min_duration": 31, "duration": 22},
            {"auto_duration": "false"},
        ]:
            with self.assertRaises(ValueError):
                plan({**SIMPLE, **extra})
        with self.assertRaises(ValueError):
            generate(dict(SIMPLE, brand_brief="需要专门措辞"))

    def test_time(self):
        tasks = plan(dict(EXAMPLE, duration=20, auto_duration=False, min_duration=30), seed=3)
        self.assertEqual({task.seconds for task in tasks}, {20})
        self.assertTrue(all(20 <= task.seconds <= 25 for task in plan(EXAMPLE)))

    def test_selection(self):
        task = plan(dict(SIMPLE, regions=["au"], styles=["戒指"]))[0]
        rng = random.Random(0)
        used, families = Counter(), Counter()
        for _ in range(10):
            self.assertFalse(_select(task, "", used, families, rng)["multi"])
        self.assertTrue(all(n == 1 for n in used.values()))

    def test_scale(self):
        big = {f"c{i}": {} for i in range(100)}
        rows = {f"row{i}": {} for i in range(960)}
        links = {code: {"copy": f"c{i % 100}", "visual": next(iter(VISUAL))} for i, code in enumerate(rows)}
        self.assertEqual(validate_links(rows, links, big, VISUAL), [])
        rows["new"] = {}
        self.assertEqual(validate_links(rows, links, big, VISUAL), ["new"])
        with self.assertRaises(ValueError):
            validate_links(rows, links, {}, VISUAL)

    def test_two_banks(self):
        self.assertEqual(set(COPY), {r["copy"] for r in LINKS.values()})
        self.assertEqual(set(VISUAL), {r["visual"] for r in LINKS.values()})
        self.assertGreater(len({(r["copy"], r["visual"]) for r in LINKS.values()}), len(COPY))
        for c in COPY:
            self.assertTrue(all(k in COPY[c]["examples"]["zh"] for k in ("host", "visitor")))

    def test_prompt_does_not_change_copy(self):
        rows = generate(EXAMPLE, seed=8, with_prompts=True)
        plain = generate(EXAMPLE, seed=8)
        for row in rows:
            prompt = row.pop("video_prompt")
            self.assertEqual("".join(re.findall("花花「(.*)」", prompt)), row["copywriting"])
            self.assertIn(row["region"] + "当前展厅", prompt)
            self.assertNotRegex(prompt, r"窗边|[CVPZON]\d{2}|@图片|@音频")
            self.assertNotIn("、」", prompt)
        self.assertEqual(plain, rows)

    def test_tw_hk_write_traditional_and_keep_approved_words(self):
        for region, sample, legacy in (
            ("台灣", "在台灣拾花集珠寶挑翡翠手鐲時，兩隻一起試戴才看得出哪隻更襯膚色。戴着很踏實。",
             "在台湾拾花集珠宝挑翡翠手镯时，两只一起试戴才看得出哪只更衬肤色。"),
            ("香港", "喺香港拾花集珠寶揀翡翠手鐲，兩隻擺埋一齊睇先知邊隻襯衫。",
             "喺香港拾花集珠宝拣翡翠手镯，两只摆埋一齐睇先知边只衬衫。"),
        ):
            req = {"regions": [region], "styles": ["手鐲"]}
            for source in (sample, legacy):
                prompts = []

                def fake(prompt, count):
                    prompts.append(prompt)
                    return [source]

                [row] = generate(req, writer=fake, with_prompts=True, seed=6)
                self.assertEqual(len(prompts), 1)
                self.assertIn("直接用繁体中文写", prompts[0])
                self.assertIn("镜头指示、声音指示和其他说明用简体中文", prompts[0])
                self.assertIn('"必讲款式": ["手鐲"]', prompts[0])
                self.assertEqual(row["copywriting"], source)
                self.assertEqual("".join(re.findall("花花「(.*)」", row["video_prompt"])), source)
                self.assertEqual("全片只说香港粤语" in row["video_prompt"], region == "香港")
                self.assertEqual("全片只说台湾自然国语" in row["video_prompt"], region == "台灣")
            [offline] = generate(req, with_prompts=True, seed=6)
            self.assertIn("拾花集珠寶", offline["copywriting"])
            self.assertIn("手鐲", offline["copywriting"])
            self.assertEqual("".join(re.findall("花花「(.*)」", offline["video_prompt"])), offline["copywriting"])

    def test_only_tw_and_hk_generate_traditional(self):
        from .language import copy_language_rule

        for market in MARKETS:
            [row] = generate({"regions": [market], "styles": ["手镯"]}, with_prompts=True, seed=6)
            traditional = market in {"tw", "hk"}
            self.assertEqual("繁体中文" in copy_language_rule(market), traditional)
            self.assertIn("手鐲" if traditional else "手镯", row["copywriting"])
            self.assertIn("本条展示手镯", row["video_prompt"])
            self.assertEqual("".join(re.findall("花花「(.*)」", row["video_prompt"])), row["copywriting"])

    def test_visual_follows_approved_words(self):
        copy = "看这只手镯。自然光下看底子和通透。你喜欢哪一种颜色？"
        shape = visual_choice(copy, ["手镯"], Counter(), random.Random(4))
        self.assertIn("自然光", shape["name"])
        p = video_prompt(copy, role="visitor", region="新加坡", products=["手镯"], seconds=20, seed=4)
        self.assertIn("访客", p)
        self.assertIn("19–20 秒", p)
        self.assertIn("微距", p)

    def test_every_shot_plan_preserves_identical_copy(self):
        copy = "我在拾花集珠寶看手鐲。吊墜、戒指也帶來一起配。這套你覺得怎麼樣？"
        sequences = set()
        for code in VISUAL:
            prompt = video_prompt(
                copy,
                region="台湾",
                role="visitor",
                products=["手鐲", "吊墜", "戒指"],
                seconds=20,
                visual_id=code,
            )
            self.assertEqual("".join(re.findall("花花「(.*)」", prompt)), copy)
            self.assertIn("本条展示手镯、吊坠、戒指", prompt)
            self.assertNotIn("、」", prompt)
            sequences.add(prompt)
        self.assertEqual(len(sequences), len(VISUAL))
        with self.assertRaises(ValueError):
            video_prompt(
                copy, region="台湾", role="host", products=["手鐲"], seconds=20, visual_id="missing"
            )

    def test_quality(self):
        from dataclasses import replace

        t = plan(SIMPLE)[0]
        for text in [
            "手镯吊坠戒指",
            "拾花集的手镯",
            "拾花集手镯吊坠戒指Z12",
            "拾花集手镯吊坠戒指原石",
            "拾花集手镯吊坠戒指窗边看种水",
            "拾花集手镯吊坠戒指我们店",
        ]:
            with self.assertRaises(ValueError):
                _check(text, replace(t, role="visitor"))
        with self.assertRaises(ValueError):
            _check("我第一次来逛拾花集手镯吊坠戒指", replace(t, role="host"))

    def test_wording_applies_to_spoken_text_and_shot_directions(self):
        base = "新加坡拾花集珠宝的手镯、吊坠、戒指，在自然光下看底子和通透。"
        task = plan(SIMPLE)[0]
        self.assertEqual(_check(base, task), base)
        for phrase in ("线上", "网络", "网上", "窗边", "線上", "網絡", "網路", "網上", "窗邊", "窗 邊", "网\u200b上"):
            with self.subTest(phrase=phrase):
                with self.assertRaisesRegex(ValueError, "禁用词"):
                    _check(base + phrase, task)
                with self.assertRaisesRegex(ValueError, "禁用词"):
                    video_prompt(base + phrase, region="新加坡", role="host", products=["手镯"], seconds=16)
        with self.assertRaisesRegex(ValueError, "禁用词"):
            video_prompt(base, region="新加坡", role="host", products=["窗边展示手镯"], seconds=16)

    def test_market_role_and_spoken_capacity(self):
        from dataclasses import replace

        task = replace(plan(SIMPLE)[0], role="visitor")
        base = "新加坡拾花集珠宝的手镯、吊坠、戒指，在自然光下看底子和通透。"
        self.assertTrue(_check(base + "项链刚好落在锁骨线上。", task))
        with self.assertRaisesRegex(ValueError, "地区"):
            _check(base.replace("新加坡", "美国"), task)
        with self.assertRaisesRegex(ValueError, "访客"):
            _check(base + "我是拾花集珠宝的店长花花。", task)
        for phrase in ("靠窗看货", "微信下單", "远程购买", "網購"):
            with self.assertRaisesRegex(ValueError, "禁用词"):
                _check(base + phrase, task)
        with self.assertRaisesRegex(ValueError, "时长"):
            plan(dict(SIMPLE, duration=4))
        with self.assertRaisesRegex(ValueError, "超出"):
            video_prompt(base, region="新加坡", role="visitor", products=["手镯"], seconds=4)
        lead = "我在新加坡挑翡翠戒指才发现颜色深浅影响肤色；"
        self.assertEqual(_intro(lead + "这只是浅绿。"), _intro(lead + "那只是深绿。"))

    def test_forbidden_wording_retry_then_stop(self):
        good = "在新加坡拾花集珠宝把手镯、吊坠和戒指放在一起试戴，才发现浅色最衬我。"
        calls = []

        def retry(prompt, count):
            calls.append(prompt)
            return ["网上挑款。" + good if len(calls) == 1 else good]

        result = generate(SIMPLE, writer=retry, with_prompts=True)
        self.assertEqual(len(calls), 2)
        self.assertIn("禁用词", calls[1])
        self.assertEqual(result[0]["copywriting"], good)
        self.assertNotIn("网上", result[0]["video_prompt"])
        with self.assertRaisesRegex(ValueError, "禁用词"):
            generate(SIMPLE, writer=lambda *_: ["窗边试戴。" + good])

    def test_retry_selection_and_privacy(self):
        calls = []

        def fake(prompt, count):
            calls.append(prompt)
            self.assertEqual(count, 2)
            if len(calls) == 1:
                return ["只写手镯", "只写手镯"]
            return [
                "我在新加坡逛拾花集珠宝展厅才发现，单看最亮眼的戒指跟手镯、吊坠搭起来却太抢眼。",
                "在新加坡送妈妈翡翠最怕尺寸不对，拾花集珠宝的吊坠比手镯和戒指容易挑。",
            ]

        rows = generate(dict(SIMPLE, variants_per_region=2, brand_brief="节日送礼"), writer=fake)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(rows), 2)
        self.assertIn("节日送礼", calls[0])
        self.assertIn("上次", calls[1])
        self.assertTrue(calls[1].startswith(calls[0]))
        self.assertFalse(
            re.search(r"窗边|[ZPON]\d\d|老彭|张圆圆|老苏|@图片|@音频|S03|九百坪|三千平方", calls[0])
        )
        self.assertEqual(sum(s["flow"] in calls[0] for s in COPY.values()), 2)

    def test_reject_repetition(self):
        calls = []

        def repeat(prompt, count):
            calls.append(prompt)
            return ["新加坡拾花集珠宝这两件翡翠摆在一起才看得出哪件更通透。手镯吊坠戒指都很美。", "新加坡拾花集珠宝这两件翡翠摆在一起才看得出哪件更通透。吊坠手镯戒指怎么挑？"]

        with self.assertRaisesRegex(ValueError, "重复"):
            generate(dict(SIMPLE, variants_per_region=2), writer=repeat)
        self.assertEqual(len(calls), 2)

    def test_cli_adapter_without_external_call(self):
        def mock_run(cmd, **kwargs):
            self.assertIn("read-only", cmd)
            self.assertIn("新加坡", kwargs["input"])
            Path(cmd[cmd.index("--output-last-message") + 1]).write_text(
                json.dumps({"copies": ["在新加坡挑翡翠最怕搭错颜色，去拾花集珠宝把手镯、吊坠和戒指一起试就清楚了。"]})
            )
            return subprocess.CompletedProcess(cmd, 0)

        with (
            patch("shutil.which", return_value="/mock/codex"),
            patch("subprocess.run", side_effect=mock_run),
        ):
            self.assertEqual(len(generate(SIMPLE, mode="codex")), 1)

    def test_cli(self):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "showroom_copy", "--json"],
            input=json.dumps(EXAMPLE),
            text=True,
            cwd=ROOT.parent,
            capture_output=True,
            check=True,
        )
        self.assertEqual(len(json.loads(proc.stdout)), 10)

    def test_markets(self):
        for product in (
            ["手镯"],
            ["手镯", "吊坠", "戒指"],
            ["戒指", "项链", "胸针耳饰", "手镯", "手链", "手串"],
        ):
            for share in (1, 5, 9):
                result = generate(
                    {
                        "regions": list(MARKETS),
                        "styles": product,
                        "duration": 15,
                        "variants_per_region": 20,
                        "host_share_tenths": share,
                    },
                    seed=10,
                )
                self.assertEqual(len(result), 260)
                self.assertEqual(len({x["copywriting"] for x in result}), 260)


if __name__ == "__main__":
    unittest.main()
