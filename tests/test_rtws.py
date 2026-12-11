import sys, time, json, threading, urllib.request
sys.path.insert(0, sys.argv[1])
import rtws
URL = "ws://127.0.0.1:8899/realtime/v1/websocket?apikey=k&vsn=1.0.0"
def ok(c, m): assert c, m; print("OK ", m)
got_a, got_b, st = [], [], []
a = rtws.Channel(URL, "rc-test", lambda e, p: got_a.append((e, p)), lambda s: st.append(s))
b = rtws.Channel(URL, "rc-test", lambda e, p: got_b.append((e, p)))
other = []
c = rtws.Channel(URL, "rc-other", lambda e, p: other.append(e))
for x in (a, b, c): x.start()
def wait(cond, t=5):
    end = time.time() + t
    while time.time() < end and not cond(): time.sleep(0.02)
    return cond()
ok(wait(lambda: a.state == b.state == c.state == "joined"), "all three channels joined")
ok(a.send("hi", {"n": 1}) and wait(lambda: got_b == [("hi", {"n": 1})]), "message A -> B")
ok(got_a == [] and other == [], "no echo to the sender, other channels unaffected")
big = {"jpg": "A" * 250000}
a.send("fr", big); ok(wait(lambda: len(got_b) == 2) and got_b[1][1] == big, "a 250 KB message crosses intact")
for i in range(300): a.send("mv", {"i": i}, latest_key="mv")        # replaced while queued: not all of them need to arrive, the last must
ok(wait(lambda: got_b[-1] == ("mv", {"i": 299})), "latest-wins messages end with the newest")
ok(a.pending() == 0, "queue drained")
n0 = len(got_b)
urllib.request.urlopen("http://127.0.0.1:8900/kick").read()           # server drops everyone
ok(wait(lambda: a.state == "connecting" or a.state == "joined") , "noticed the drop")
ok(wait(lambda: a.state == b.state == "joined", 12), "both re-joined by themselves")
a.send("again", {}); ok(wait(lambda: got_b[-1][0] == "again"), "works after reconnecting")
# bad key -> join refused
bad = rtws.Channel("ws://127.0.0.1:8899/realtime/v1/websocket?vsn=1.0.0", "x", lambda e, p: None); bad.start(); time.sleep(1.2)
ok(bad.state != "joined", "join without a key is refused"); bad.stop()
for x in (a, b, c): x.stop()
ok(a.state == "closed", "stop() closes")
print("rtws OK")
