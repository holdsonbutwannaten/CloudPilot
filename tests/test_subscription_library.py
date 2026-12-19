import sqlite3
import threading
import time
import unittest

from app.ai_subscriptions import Candidate
from app.subscription_library import BatchTransferItem, SubscriptionLibrary
from app.subscription_state import EpisodeStore


class CloudFixture:
    def __init__(self, completed):
        self.folders = {"target": {
            "old": {"fid": "old", "file_name": "S02E08.mkv", "size": 100},
        }, "staging": {}}
        self.completed = completed
        self.operations = []
        self.stage_id = ""

    async def resolve_fid(self, path, create=False):
        return "staging"

    async def mkdir(self, parent, name):
        self.stage_id = "stage"
        self.folders["stage"] = {}
        return "stage"

    async def share_save(self, share_id, token, fids, fid_tokens, target, pdir_fid="0"):
        self.operations.append(("share_save", share_id, fids, pdir_fid))
        self.assert_stage(target)
        return "cloud-job"

    def assert_stage(self, target):
        if target != self.stage_id:
            raise AssertionError("The replacement was sent directly to the library")

    async def task_info(self, task_id):
        if not self.completed:
            return {"status": 1}
        if not self.folders["stage"] and "new" not in self.folders["target"]:
            self.folders["stage"]["new"] = {"fid": "new", "file_name": "S02E08.mkv", "size": 200}
        return {"status": 2}

    async def ls(self, folder):
        return [dict(item) for item in self.folders[folder].values()]

    async def rename(self, fid, name):
        for folder in self.folders.values():
            if fid in folder:
                folder[fid]["file_name"] = name
                return
        raise KeyError(fid)

    async def start_move(self, fids, target):
        for fid in fids:
            self.folders[target][fid] = self.folders["stage"].pop(fid)
            self.operations.append(("move", fid))

    async def delete(self, fids):
        for fid in fids:
            self.operations.append(("delete", fid))
            self.folders["target"].pop(fid, None)
        return True


class LibraryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE subscribe(id INTEGER PRIMARY KEY, keyword TEXT NOT NULL)")
        self.db.execute("INSERT INTO subscribe VALUES(1, '演出 第二季')")
        self.db.commit()
        self.store = EpisodeStore(self.db, threading.Lock())
        self.store.update(1, 2, 8, file_id="old", file_name="S02E08.mkv",
                          watermark="watermarked", resolution=1080, state="saved")
        self.candidate = Candidate(
            share_id="share", stoken="token", parent_id="dir", file_id="remote",
            file_token="file-token", file_name="S02E08.mkv", size=200,
            url="https://pan.quark.cn/s/share", title="演出 第二季",
            path=("4K 无水印",), resolution=2160, watermark="clean",
        )

    def tearDown(self):
        self.db.close()

    async def test_delayed_replacement_resumes_and_deletes_only_after_move(self):
        cloud = CloudFixture(completed=False)
        library = SubscriptionLibrary(cloud, self.store, poll_attempts=1)
        await library.transfer(1, 2, 8, "target", self.candidate)
        self.assertIn("old", cloud.folders["target"])
        self.assertIn("task_id", self.store.get(1, 2, 8)["pending"])
        self.assertNotIn(("delete", "old"), cloud.operations)

        cloud.completed = True
        await SubscriptionLibrary(cloud, self.store, poll_attempts=1).resume(1, 2, 8)
        self.assertEqual([op for op in cloud.operations if op[0] == "share_save"], [
            ("share_save", "share", ["remote"], "dir"),
        ])
        self.assertLess(cloud.operations.index(("move", "new")), cloud.operations.index(("delete", "old")))
        current = self.store.get(1, 2, 8)
        self.assertEqual((current["file_id"], current["watermark"]), ("new", "clean"))
        self.assertIsNone(current["pending"])

    async def test_successful_task_without_destination_file_keeps_old_version(self):
        cloud = CloudFixture(completed=True)

        async def unconfirmed_move(fids, target):
            return "move-task"

        cloud.start_move = unconfirmed_move
        library = SubscriptionLibrary(cloud, self.store, poll_attempts=1)
        await library.transfer(1, 2, 8, "target", self.candidate)

        self.assertIn("old", cloud.folders["target"])
        self.assertNotIn(("delete", "old"), cloud.operations)
        self.assertEqual(self.store.get(1, 2, 8)["pending"]["move_task_id"], "move-task")

    async def test_move_with_lost_response_recovers_by_destination_id(self):
        cloud = CloudFixture(completed=True)
        flying = {}

        async def in_flight(fids, target):
            for fid in fids:
                flying[fid] = cloud.folders["stage"].pop(fid)
            raise TimeoutError

        cloud.start_move = in_flight
        library = SubscriptionLibrary(cloud, self.store, poll_attempts=1)
        with self.assertLogs("app.subscription_library", "WARNING"):
            self.assertEqual(await library.transfer(1, 2, 8, "target", self.candidate), "pending")
        pending = self.store.get(1, 2, 8)["pending"]
        pending["submitted_at"] = time.time() - 3600
        self.store.update(1, 2, 8, pending=pending)
        self.assertEqual(await library.resume(1, 2, 8), "pending")
        self.assertIn("old", cloud.folders["target"])

        cloud.folders["target"].update(flying)
        await library.resume(1, 2, 8)
        self.assertNotIn("old", cloud.folders["target"])
        self.assertEqual(self.store.get(1, 2, 8)["file_id"], "new")

    async def test_cleanup_retries_when_new_file_is_temporarily_missing_from_a_listing(self):
        cloud = CloudFixture(completed=True)
        original_list = cloud.ls
        new_file_listings = 0

        async def eventually_consistent(folder):
            nonlocal new_file_listings
            items = await original_list(folder)
            if folder == "target" and any(item["fid"] == "new" for item in items):
                new_file_listings += 1
                if new_file_listings == 2:
                    return [item for item in items if item["fid"] != "new"]
            return items

        cloud.ls = eventually_consistent
        library = SubscriptionLibrary(cloud, self.store, poll_attempts=1)
        await library.transfer(1, 2, 8, "target", self.candidate)
        self.assertIn("old", cloud.folders["target"])
        self.assertIsNotNone(self.store.get(1, 2, 8)["cleanup"])

        await library.resume(1, 2, 8)
        self.assertNotIn("old", cloud.folders["target"])
        self.assertIsNone(self.store.get(1, 2, 8)["cleanup"])

    async def test_user_correction_before_transfer_finishes_keeps_old_version(self):
        cloud = CloudFixture(completed=False)
        library = SubscriptionLibrary(cloud, self.store, poll_attempts=1)
        await library.transfer(1, 2, 8, "target", self.candidate)
        self.store.mark(1, 2, 8, "old", "clean")

        cloud.completed = True
        await library.resume(1, 2, 8)

        self.assertIn("old", cloud.folders["target"])
        self.assertNotIn(("delete", "old"), cloud.operations)
        current = self.store.get(1, 2, 8)
        self.assertEqual((current["file_id"], current["watermark"], current["user_marked"]), ("old", "clean", True))
        self.assertIsNone(current["pending"])

    async def test_replacement_preserves_a_file_shared_with_another_subscription(self):
        self.db.execute("INSERT INTO subscribe VALUES(2, '其他订阅')")
        self.db.commit()
        self.store.update(2, 2, 8, state="saved", file_id="old", watermark="unknown")
        cloud = CloudFixture(completed=True)

        await SubscriptionLibrary(cloud, self.store, poll_attempts=1).transfer(1, 2, 8, "target", self.candidate)

        self.assertIn("old", cloud.folders["target"])
        self.assertEqual(self.store.get(1, 2, 8)["file_id"], "new")

    async def test_manual_mark_cannot_be_replaced_by_the_same_source(self):
        self.store.update(1, 2, 8, source_ref=["share", "remote"])
        cloud = CloudFixture(completed=True)
        await SubscriptionLibrary(cloud, self.store, poll_attempts=1).transfer(1, 2, 8, "target", self.candidate)
        self.assertEqual(cloud.operations, [])
        self.assertEqual(self.store.get(1, 2, 8)["file_id"], "old")

    async def test_queued_task_does_not_move_a_partially_visible_file(self):
        cloud = CloudFixture(completed=False)

        async def queued(task_id):
            cloud.folders["stage"]["new"] = {"fid": "new", "file_name": "S02E08.mkv", "size": 200}
            return {"status": 0}

        cloud.task_info = queued
        await SubscriptionLibrary(cloud, self.store, poll_attempts=1).transfer(1, 2, 8, "target", self.candidate)
        self.assertEqual(cloud.operations, [("share_save", "share", ["remote"], "dir")])

    async def test_auto_rename_and_4k_upgrade_records_full_history(self):
        # Start with a 1080p unknown-watermark episode that already has the standard filename.
        standard_name = "演出 (2025) - S02E08.mkv"
        target_dir = "/影视/电视剧/演出 (2025)/Season 02"
        self.store.update(
            1, 2, 8, file_id="old", file_name=standard_name,
            watermark="unknown", resolution=1080, state="saved", target_id="target",
        )
        cloud = CloudFixture(completed=True)
        cloud.folders["target"]["old"]["file_name"] = standard_name

        async def staged_task(task_id):
            if not cloud.folders["stage"] and "new" not in cloud.folders["target"]:
                cloud.folders["stage"]["new"] = {
                    "fid": "new", "file_name": "2025.08.08_原始发布名_4K.mkv",
                    "size": 500, "video_width": 3840, "video_height": 2160,
                }
            return {"status": 2}

        cloud.task_info = staged_task
        cand = Candidate(
            share_id="share4k", stoken="token", parent_id="dir", file_id="remote4k",
            file_token="ft", file_name="2025.08.08_原始发布名_4K.mkv", size=500,
            url="https://pan.quark.cn/s/share4k", title="演出 第二季 4K 资源包",
            path=("4K",), resolution=2160, watermark="unknown",
        )
        outcome = await SubscriptionLibrary(cloud, self.store, poll_attempts=1).transfer(
            1, 2, 8, "target", cand,
            target_name=standard_name, target_dir=target_dir, replace_reason="upgrade_4k",
        )
        self.assertEqual(outcome, "saved")
        self.assertNotIn("old", cloud.folders["target"])
        # Final file in target directory must have the clean standard filename after old file removal.
        self.assertEqual(cloud.folders["target"]["new"]["file_name"], standard_name)
        current = self.store.get(1, 2, 8)
        self.assertEqual((current["file_id"], current["file_name"], current["resolution"]), ("new", standard_name, 2160))
        row = self.db.execute(
            "SELECT source_title, original_name, filename, target_path, resolution, action, url "
            "FROM subscription_history WHERE subscribe_id=1 AND file_id='new'"
        ).fetchone()
        self.assertEqual(row, (
            "演出 第二季 4K 资源包",
            "2025.08.08_原始发布名_4K.mkv",
            standard_name,
            f"{target_dir}/{standard_name}",
            2160,
            "upgrade",
            "https://pan.quark.cn/s/share4k",
        ))

    async def test_batch_transfer_saves_renames_and_moves_multiple_episodes_in_one_call(self):
        for ep in (1, 2, 3):
            self.store.update(1, 2, ep, title=f"Episode {ep}")

        class BatchCloud:
            def __init__(self):
                self.folders = {"target": {}, "staging": {}}
                self.resolve_calls = 0
                self.mkdir_calls = 0
                self.share_save_calls = []
                self.move_calls = []
                self.delete_calls = []
                self.stage_id = ""
                self.tasks = {}

            async def resolve_fid(self, path, create=False):
                self.resolve_calls += 1
                return "staging"

            async def mkdir(self, parent, name):
                self.mkdir_calls += 1
                self.stage_id = f"stage-{self.mkdir_calls}"
                self.folders[self.stage_id] = {}
                return self.stage_id

            async def share_save(self, share_id, token, fids, fid_tokens, target, pdir_fid="0"):
                self.share_save_calls.append((share_id, list(fids), pdir_fid))
                saved_fids = []
                for fid in fids:
                    new_fid = f"new-{fid}"
                    ep_num = int(fid.split("-")[1])
                    self.folders[target][new_fid] = {
                        "fid": new_fid,
                        "file_name": f"raw_ep{ep_num}.mkv",
                        "size": 1000 + ep_num,
                        "video_width": 3840,
                        "video_height": 2160,
                    }
                    saved_fids.append(new_fid)
                self.tasks["batch-job"] = saved_fids
                return "batch-job"

            async def task_info(self, task_id):
                return {"status": 2, "save_as": {"save_as_top_fids": self.tasks.get(task_id, [])}}

            async def ls(self, folder):
                return [dict(item) for item in self.folders[folder].values()]

            async def rename(self, fid, name):
                for folder in self.folders.values():
                    if fid in folder:
                        folder[fid]["file_name"] = name
                        return
                raise KeyError(fid)

            async def start_move(self, fids, target):
                self.move_calls.append(list(fids))
                for fid in fids:
                    self.folders[target][fid] = self.folders[self.stage_id].pop(fid)
                return None

            async def delete(self, fids):
                self.delete_calls.append(list(fids))
                for fid in fids:
                    self.folders.pop(fid, None)
                return True

        cloud = BatchCloud()
        library = SubscriptionLibrary(cloud, self.store, poll_attempts=1, defer_stage_cleanup=True)
        items = [
            BatchTransferItem(
                episode=ep,
                candidate=Candidate(
                    share_id="sh1", stoken="tok1", parent_id="dir1",
                    file_id=f"src-{ep}", file_token=f"ft-{ep}",
                    file_name=f"raw_ep{ep}.mkv", size=1000 + ep,
                    url="https://pan.quark.cn/s/sh1", title="演出 第二季 4K",
                    path=("4K",), resolution=2160, watermark="clean",
                ),
                target_name=f"演出 (2025) - S02E0{ep}.mkv",
            )
            for ep in (1, 2, 3)
        ]

        outcomes = await library.transfer_batch(1, 2, "target", "/影视/电视剧/演出/Season 02", items)
        await library.flush_stage_cleanup()

        self.assertEqual(outcomes, {1: "saved", 2: "saved", 3: "saved"})
        self.assertEqual(cloud.resolve_calls, 1)
        self.assertEqual(cloud.mkdir_calls, 1)
        self.assertEqual(cloud.share_save_calls, [("sh1", ["src-1", "src-2", "src-3"], "dir1")])
        self.assertEqual(len(cloud.move_calls), 1)
        self.assertEqual(set(cloud.move_calls[0]), {"new-src-1", "new-src-2", "new-src-3"})
        self.assertEqual(cloud.delete_calls, [["stage-1"]])
        for ep in (1, 2, 3):
            row = self.store.get(1, 2, ep)
            self.assertEqual(row["state"], "saved")
            self.assertEqual(row["file_name"], f"演出 (2025) - S02E0{ep}.mkv")

    async def test_batch_transfer_reject_abandons_cleanly_for_single_fallback(self):
        for ep in (1, 2):
            self.store.update(1, 2, ep, title=f"Episode {ep}")
        cloud = CloudFixture(completed=True)

        async def reject_batch(*args, **kwargs):
            raise ValueError("Batch rejected")

        cloud.share_save = reject_batch
        library = SubscriptionLibrary(cloud, self.store, poll_attempts=1)
        items = [
            BatchTransferItem(
                episode=ep,
                candidate=Candidate(
                    share_id="sh1", stoken="tok1", parent_id="dir1",
                    file_id=f"src-{ep}", file_token=f"ft-{ep}",
                    file_name=f"ep{ep}.mkv", size=200,
                    url="https://pan.quark.cn/s/sh1", title="演出",
                    path=(), resolution=2160, watermark="unknown",
                ),
                target_name=f"S02E0{ep}.mkv",
            )
            for ep in (1, 2)
        ]
        outcomes = await library.transfer_batch(1, 2, "target", "/影视", items)
        self.assertEqual(outcomes, {1: "failed", 2: "failed"})
        for ep in (1, 2):
            row = self.store.get(1, 2, ep)
            self.assertEqual(row["state"], "missing")
            self.assertIsNone(row["pending"])

    async def test_deferred_cleanup_caches_staging_root_and_deletes_stages_in_one_call(self):
        for ep in (1, 2):
            self.store.update(1, 2, ep, title=f"Episode {ep}")
        resolve_calls = 0
        delete_calls = []
        stage_seq = 0
        cloud = CloudFixture(completed=True)
        cloud.folders["target"].clear()

        async def resolve_fid(path, create=False):
            nonlocal resolve_calls
            resolve_calls += 1
            return "staging"

        async def mkdir(parent, name):
            nonlocal stage_seq
            stage_seq += 1
            sid = f"stage-{stage_seq}"
            cloud.folders[sid] = {}
            return sid

        async def share_save(share_id, token, fids, fid_tokens, target, pdir_fid="0"):
            fid = fids[0]
            cloud.folders[target][f"copy-{fid}"] = {"fid": f"copy-{fid}", "file_name": f"{fid}.mkv", "size": 200}
            return f"task-{fid}"

        async def task_info(task_id):
            fid = task_id.removeprefix("task-")
            return {"status": 2, "save_as": {"save_as_top_fids": [f"copy-{fid}"]}}

        async def start_move(fids, target):
            for fid in fids:
                src_folder = next(f for f in cloud.folders.values() if fid in f)
                cloud.folders[target][fid] = src_folder.pop(fid)

        async def delete(fids):
            delete_calls.append(list(fids))
            for fid in fids:
                cloud.folders.pop(fid, None)
            return True

        cloud.resolve_fid = resolve_fid
        cloud.mkdir = mkdir
        cloud.share_save = share_save
        cloud.task_info = task_info
        cloud.start_move = start_move
        cloud.delete = delete

        library = SubscriptionLibrary(cloud, self.store, poll_attempts=1, defer_stage_cleanup=True)
        for ep in (1, 2):
            cand = Candidate(
                share_id=f"s{ep}", stoken="tok", parent_id="0",
                file_id=f"f{ep}", file_token="ft", file_name=f"f{ep}.mkv", size=200,
                url=f"https://pan.quark.cn/s/s{ep}", title="演出",
                path=(), resolution=2160, watermark="clean",
            )
            outcome = await library.transfer(1, 2, ep, "target", cand, target_name=f"S02E0{ep}.mkv")
            self.assertEqual(outcome, "saved")

        self.assertEqual(delete_calls, [])
        await library.flush_stage_cleanup()
        self.assertEqual(resolve_calls, 1)
        self.assertEqual(delete_calls, [["stage-1", "stage-2"]])

    async def test_4k_upgrade_abandons_staged_file_with_mismatched_duration_or_aspect_ratio(self):
        self.store.update(
            1, 1, 1,
            file_id="old1080", file_name="你好，星期六 (2022) - S01E01.mp4",
            resolution=1080, watermark="unknown", state="saved",
            duration=5400, width=1920, height=1080,
        )
        cloud = CloudFixture(completed=True)
        cloud.folders["target"] = {
            "old1080": {"fid": "old1080", "file_name": "你好，星期六 (2022) - S01E01.mp4", "size": 2_000_000_000},
        }

        async def stage_wrong_drama(task_id):
            cloud.folders["stage"]["bad4k"] = {
                "fid": "bad4k", "file_name": "S01E01.2026.2160p.mkv", "size": 1_480_000_000,
                "duration": 2742, "video_width": 3840, "video_height": 1608,
            }
            return {"status": 2}

        cloud.task_info = stage_wrong_drama
        library = SubscriptionLibrary(cloud, self.store, poll_attempts=1)
        bad_cand = Candidate(
            share_id="sh-bad", stoken="tok", parent_id="0", file_id="f-bad",
            file_token="ft-bad", file_name="S01E01.2026.2160p.mkv", size=1_480_000_000,
            url="https://pan.quark.cn/s/sh-bad", title="你好，星期六 2022",
            path=(), resolution=2160, watermark="unknown",
        )
        outcome = await library.transfer(
            1, 1, 1, "target", bad_cand,
            target_name="你好，星期六 (2022) - S01E01.mkv",
            replace_reason="upgrade_4k", expected_runtime=90, kind="tv",
        )
        self.assertEqual(outcome, "failed")
        self.assertIn("old1080", cloud.folders["target"])
        self.assertNotIn("bad4k", cloud.folders["target"])
        self.assertEqual(self.store.get(1, 1, 1)["file_id"], "old1080")

        # Valid 4K 16:9 ~90m replacement should succeed and persist duration/dimensions.
        async def stage_good_4k(task_id):
            cloud.folders["stage"]["good4k"] = {
                "fid": "good4k", "file_name": "20220101_4K.mkv", "size": 7_600_000_000,
                "duration": 5380, "video_width": 3840, "video_height": 2160,
            }
            return {"status": 2}

        cloud.task_info = stage_good_4k
        good_cand = Candidate(
            share_id="sh-good", stoken="tok", parent_id="0", file_id="f-good",
            file_token="ft-good", file_name="20220101_4K.mkv", size=7_600_000_000,
            url="https://pan.quark.cn/s/sh-good", title="你好，星期六 2022",
            path=(), resolution=2160, watermark="unknown",
            duration=5380, width=3840, height=2160,
        )
        outcome2 = await library.transfer(
            1, 1, 1, "target", good_cand,
            target_name="你好，星期六 (2022) - S01E01.mkv",
            replace_reason="upgrade_4k", expected_runtime=90, kind="tv",
        )
        self.assertEqual(outcome2, "saved")
        row = self.store.get(1, 1, 1)
        self.assertEqual((row["file_id"], row["duration"], row["width"], row["height"]), ("good4k", 5380, 3840, 2160))

    def test_upgrade_and_duplicate_media_guards(self):
        from app.main import _candidate_upgrades, _is_duplicate_media

        stored = {
            "file_id": "old", "resolution": 1080, "watermark": "unknown",
            "duration": 4620, "width": 1920, "height": 1080,
        }
        short_clip = Candidate(
            "sh", "tok", "0", "f1", "ft", "clip.mkv", 354_000_000,
            "https://pan.quark.cn/s/sh", "哈哈哈哈哈", (), 2160, "unknown",
            duration=508, width=3840, height=2160,
        )
        self.assertEqual(_candidate_upgrades(stored, short_clip, kind="tv", expected_runtime=77), (False, ""))

        wide_drama = Candidate(
            "sh", "tok", "0", "f2", "ft", "S01E01.mkv", 1_480_000_000,
            "https://pan.quark.cn/s/sh", "你好，星期六", (), 2160, "unknown",
            duration=4600, width=3840, height=1608,
        )
        self.assertEqual(_candidate_upgrades(stored, wide_drama, kind="tv", expected_runtime=77), (False, ""))

        # Same-share 24KB-diff duplicate (5Ha 第02期加更(2) vs 第03期加更) -> rejected
        used_media = [(35, "79c950e22bf4", 1761, 3_567_842_077)]
        dup_ep34 = Candidate(
            "79c950e22bf4", "tok", "0", "f34", "ft", "5Ha.第02期加更(2).mkv", 3_567_818_022,
            "https://pan.quark.cn/s/79c950e22bf4", "哈哈哈哈哈", (), 2160, "unknown", duration=1761,
        )
        self.assertTrue(_is_duplicate_media(dup_ep34, 34, used_media, set()))

        # Distinct CBR episodes with same duration but 380KB size diff -> allowed
        used_cbr = [(13, "f272072225bb", 5380, 8_198_338_555)]
        distinct_cbr = Candidate(
            "f272072225bb", "tok", "0", "f43", "ft", "2026.11.07_1107期_4K.mp4", 8_197_958_859,
            "https://pan.quark.cn/s/f272072225bb", "你好，星期六", (), 2160, "unknown", duration=5380,
        )
        self.assertFalse(_is_duplicate_media(distinct_cbr, 43, used_cbr, set()))

        # Exact cross-season duplicate (S02E03 == S00E47) -> rejected
        sibling_sigs = {(1_296_310_546, 1429)}
        cross_dup = Candidate(
            "other", "tok", "0", "f3", "ft", "ep3.mkv", 1_296_310_546,
            "https://pan.quark.cn/s/other", "现在就出发", (), 2160, "unknown", duration=1429,
        )
        self.assertTrue(_is_duplicate_media(cross_dup, 3, [], sibling_sigs))
