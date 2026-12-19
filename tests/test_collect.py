import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

LOAD=importlib.util.spec_from_file_location("collect",Path(__file__).resolve().parents[1]/"youtube-study/scripts/collect.py")
M=importlib.util.module_from_spec(LOAD)
LOAD.loader.exec_module(M)

A="AbcDef012_3"
B="zYxWvU987-6"
C="GHIjkl01234"
D="MNOpqr05678"
BASE="https://www.youtube.com"

class Fake:
    def __init__(self, outcomes=()):
        self.outcomes=list(outcomes)
        self.calls=[]
    def __call__(self, argv, **kwargs):
        self.calls.append((argv,kwargs))
        mode, data=self.outcomes.pop(0)
        if mode=="json":
            return subprocess.CompletedProcess(argv,0,json.dumps(data),"")
        if mode=="err":
            return subprocess.CompletedProcess(argv,1,"",data)
        if mode=="rate":
            return subprocess.CompletedProcess(argv,1,"","ERROR: HTTP Error 429: Too Many Requests")
        if mode=="write":
            raw=Path(argv[argv.index("--output")+1])
            filename, content=data
            raw.with_name(filename).write_bytes(content)
            return subprocess.CompletedProcess(argv,0,"","")
        raise AssertionError(mode)

def public(v):
    return {"id":v,"availability":"public","live_status":"not_live","title":"test fixture","duration":20}
def tab(*ids):
    return {"entries":[{"id":v,"title":"stub inventory"} if isinstance(v,str) else v for v in ids]}
VTT=b"WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nhi\n"
MP4=b"\x00\x00\x00\x20ftypisom"+b"\x00"*80

class CollectTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out=Path(self.tmp.name)/"out"
    def run_mode(self, fake, url, mode, *flags):
        args=M.parser().parse_args([url,"--mode",mode,"--out",str(self.out),*flags])
        return M.run(args,runner=fake,executable="/bin/fake-yt-dlp")
    def read(self):
        return json.loads((self.out/"manifest.json").read_text())
    def test_url_validation_exact_hosts_no_userinfo_no_args_and_protocol(self):
        for bad in [
            "https://youtube.com.evil.test/watch?v="+A,"https://youtube.com@evil.test/watch?v="+A,
            "https://name@www.youtube.com/watch?v="+A,"http://youtube.com/watch?v="+A,"file:///var/tmp/abc",
            "--exec=sh","https://youtu.be:443/"+A,"https://youtube.com/playlist?list=PLTest",
            BASE+"/watch?v="+A+"&v="+B, BASE+"/%2e%2e/watch?v="+A,BASE+"/@test%2fadmin",
            BASE+"/shorts/aabb",BASE+"/@x//shorts", BASE+"/@x/community",
        ]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError): M.parse_url(bad)
        for u in [BASE+"/watch?v="+A+"&si=abc","https://m.youtube.com/shorts/"+A,
                  "https://youtu.be/"+A+"?t=12",BASE+"/live/"+A+"?feature=share"]:
            self.assertEqual(M.parse_url(u),("video",BASE+"/watch?v="+A,A))
        for segment in ["@hello","@%E6%97%A5%E6%9C%AC","c/SomeOne","user/hello","channel/UC"+"a"*22]:
            self.assertEqual(M.parse_url(BASE+"/"+segment+"/streams")[2],"streams")
    def test_independent_authorization_exact_flags_before_network(self):
        fake=Fake()
        with self.assertRaises(ValueError):
            self.run_mode(fake,BASE+"/watch?v="+A,"both","--allow-video-download")
        self.assertFalse(self.out.exists())
        self.assertEqual(fake.calls,[])
    def test_inventory_round_robin_dedup_and_args(self):
        fake=Fake([("json",tab(A,B,{"id":D,"availability":"unlisted"})),("json",tab(A,C)),("json",tab(D))])
        code,result=self.run_mode(fake,BASE+"/@test","both","--inventory-only","--limit","3")
        self.assertEqual((code,result["selected"]),(0,3))
        self.assertEqual(self.read()["collections"][BASE+"/@test"]["ids"],[A,D,B])
        for argv,_ in fake.calls:
            self.assertIn("--flat-playlist",argv)
            self.assertIn("--ignore-config",argv)
            self.assertIn("--no-cookies",argv)
            self.assertIn("--no-cookies-from-browser",argv)
            self.assertIn("--no-plugin-dirs",argv)
            self.assertIn("youtube:skip=translated_subs",argv)
            self.assertNotIn("--write-subs",argv)
            self.assertEqual(argv[-2],"--")
        self.assertFalse((self.out/"items").exists())
    def test_missing_tab_is_empty_but_real_failure_is_reported(self):
        fake=Fake([("json",tab(A)),("err","This channel does not have a shorts tab."),("json",tab())])
        code,result=self.run_mode(fake,BASE+"/@single","transcript","--inventory-only","--all")
        self.assertEqual((code,result["selected"]),(0,1))
        self.assertEqual(self.read()["collections"][BASE+"/@single"]["inventory_tabs"]["shorts"],[])
    def test_partial_channel_inventory_reports_candidates_and_non_absent_error(self):
        fake=Fake([("json",tab(A)),("err","ERROR: connection reset"),("json",tab(B))])
        code,result=self.run_mode(fake,BASE+"/@partial","transcript","--inventory-only")
        self.assertEqual((code,result["status"],result["selected"]),(1,"partial",2))
        self.assertIn("shorts",self.read()["collections"][BASE+"/@partial"]["tab_errors"])
    def test_success_resumes_checksum_per_mode_and_locale(self):
        fake=Fake([("json",public(A)),("write",("item.en-US.vtt",VTT)),("write",("item.mp4",MP4))])
        code,result=self.run_mode(fake,BASE+"/watch?v="+A,"both","--langs","en-us","--allow-transcript-download","--allow-video-download")
        self.assertEqual((code,result["completed"]),(0,2))
        records=self.read()["videos"][A]["modes"]
        self.assertEqual(records["transcript"]["languages"],["en-US"])
        self.assertEqual(len(records["video"]["files"][0]["sha256"]),64)
        for record in records.values():
            for item in record["files"]:
                self.assertTrue((self.out/item["path"]).is_file())
        fake=Fake()
        code,result=self.run_mode(fake,BASE+"/shorts/"+A,"both","--langs","en-US","--allow-transcript-download","--allow-video-download")
        self.assertEqual((code,result["resumed"]),(0,2))
        self.assertFalse(fake.calls)
    def test_wrong_id_restricted_and_live_never_copy(self):
        for bad in [public(B),{**public(A),"availability":"unlisted"},{**public(A),"age_limit":18},
                    {**public(A),"live_status":"is_live"}]:
            fake=Fake([("json",bad)])
            code,result=self.run_mode(fake,BASE+"/watch?v="+A,"video","--allow-video-download")
            self.assertEqual((code,result["failed"]),(1,1))
            self.assertEqual(len(fake.calls),1)
            self.assertEqual(self.read()["videos"][A]["modes"]["video"]["files"],[])
    def test_invalid_caption_blocks_success_and_no_silent_overwrite(self):
        fake=Fake([("json",public(A)),("write",("item.en.vtt",b"not captions"))])
        self.assertEqual(self.run_mode(fake,BASE+"/watch?v="+A,"transcript","--allow-transcript-download")[0],1)
        fake=Fake([("json",public(A)),("write",("item.en.vtt",VTT))])
        self.assertEqual(self.run_mode(fake,BASE+"/watch?v="+A,"transcript","--allow-transcript-download")[0],0)
        item=self.read()["videos"][A]["modes"]["transcript"]["files"][0]
        (self.out/item["path"]).write_text("different existing file")
        fake=Fake([("json",public(A)),("write",("item.en.vtt",VTT))])
        self.assertEqual(self.run_mode(fake,BASE+"/watch?v="+A,"transcript","--allow-transcript-download")[0],1)
        self.assertEqual((self.out/item["path"]).read_text(),"different existing file")
    def test_rate_limit_preserves_previous_mode_and_skips_further_calls(self):
        fake=Fake([("json",public(A)),("write",("item.en.vtt",VTT)),("rate",None)])
        code,result=self.run_mode(fake,BASE+"/watch?v="+A,"both","--allow-transcript-download","--allow-video-download")
        self.assertEqual((code,result["status"]),(75,"rate_limited"))
        m=self.read()["videos"][A]["modes"]
        self.assertEqual(m["transcript"]["status"],"complete")
        self.assertEqual(m["video"]["status"],"rate_limited")
        self.assertEqual(len(fake.calls),3)
    def test_all_checkpoints_after_429_cached_tabs_and_limit_exclusion(self):
        fake=Fake([("json",tab(A,B)),("rate",None)])
        code,_=self.run_mode(fake,BASE+"/@test","transcript","--inventory-only","--all")
        self.assertEqual(code,75)
        self.assertEqual(set(self.read()["collections"][BASE+"/@test"]["inventory_tabs"]),{"videos"})
        self.assertTrue(all("--playlist-end" not in argv for argv,_ in fake.calls))
        fake=Fake([("json",tab(C)),("json",tab(D))])
        code,result=self.run_mode(fake,BASE+"/@test","transcript","--inventory-only","--all")
        self.assertEqual((code,result["selected"]),(0,4))
        self.assertEqual(len(fake.calls),2)
        fake=Fake()
        self.assertEqual(self.run_mode(fake,BASE+"/@test","transcript","--inventory-only","--all")[1]["selected"],4)
        self.assertEqual(fake.calls,[])
    def test_original_caption_locale_is_lowercase_and_in_default_selection(self):
        self.assertEqual(M.languages("en-ORIG,en-us,zh-hans"),["en-US","en-orig","zh-Hans"])
        fake=Fake([("json",public(A)),("write",("item.en-orig.vtt",VTT))])
        code,result=self.run_mode(fake,BASE+"/watch?v="+A,"transcript","--allow-transcript-download")
        self.assertEqual((code,result["completed"]),(0,1))
        argv=fake.calls[-1][0]
        self.assertIn(r"^en\-orig$",argv[argv.index("--sub-langs")+1].split(","))
        record=self.read()["videos"][A]["modes"]["transcript"]
        self.assertTrue(record["files"][0]["path"].endswith("caption.en-orig.vtt"))
    def test_explicit_limit_validation_and_locale(self):
        self.assertEqual(M.languages("en-us, fil,pt-br,en-US"),["en-US","fil","pt-BR"])
        with self.assertRaises(ValueError): M.languages("en.*,--exec")
        with self.assertRaises(ValueError): self.run_mode(Fake(),BASE+"/@test","video","--inventory-only","--limit","0")
        with self.assertRaises(ValueError): self.run_mode(Fake(),BASE+"/@test","video","--inventory-only","--limit","201")
        with self.assertRaises(ValueError): self.run_mode(Fake(),BASE+"/@test","video","--inventory-only","--max-video-mib","4097")

if __name__=="__main__":
    unittest.main()
