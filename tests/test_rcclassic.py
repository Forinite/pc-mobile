import sys, json, time, base64
exec(open("/home/claude/tests/stub_import.py").read())
P = pc_app
import rcclassic
URL, KEY = "http://127.0.0.1:8799", "test-key"
rpc = lambda fn, body: P.rpc(URL, KEY, fn, body, 20)
def ok(c, m): assert c, m; print("OK ", m)
def wait(cond, t=6):
    end = time.time() + t
    while time.time() < end and not cond(): time.sleep(0.03)
    return cond()
room = P.new_room()
names = {}
for n, v in P._VK.items(): names.setdefault(v, n)
frames, ev = [], []
c = rcclassic.RcClassic((URL, KEY, room), "LAPTOP", lambda j, i: frames.append((j, i)), lambda k, d: ev.append((k, d)), P.rpc, names, poll_s=0.1)
def host_msgs():
    return [m["body"] for m in rpc("fetch_new_messages", {"p_room": room, "p_after": 0})]
c.connect()
ok(wait(lambda: "stream:on:med" in host_msgs()), "asks the other PC for the picture: " + str(host_msgs()))
rpc("put_status", {"p_room": room, "p_body": json.dumps({"nm": "OFFICE"})})
rpc("put_frame", {"p_room": room, "p_seq": 5, "p_screen_w": 1920, "p_screen_h": 1080, "p_image_b64": base64.b64encode(b"\xff\xd8abc\xff\xd9").decode()})
ok(wait(lambda: frames) and frames[0][1]["sw"] == 1920 and frames[0][0].startswith(b"\xff\xd8"), "frame arrives")
ok(c.welcome and c.welcome["name"] == "OFFICE", "welcome with the PC's name: " + str(c.welcome))
n = len(frames); time.sleep(0.5); ok(len(frames) == n, "an old frame is not fetched again")
rpc("put_frame", {"p_room": room, "p_seq": 6, "p_screen_w": 1920, "p_screen_h": 1080, "p_image_b64": base64.b64encode(b"\xff\xd8x\xff\xd9").decode()})
ok(wait(lambda: len(frames) == n + 1), "a newer frame arrives")
# click
c.mouse_move(0.5, 0.25); c.mouse_button("l", True); c.mouse_button("l", False)
ok(wait(lambda: host_msgs()[-2:] == ["mouse:50.00%,25.00%", "click"]), "left click = mouse + click: " + str(host_msgs()[-3:]))
# double click
c.mouse_move(0.1, 0.1)
for _ in range(2): c.mouse_button("l", True); c.mouse_button("l", False); time.sleep(0.1)
ok(wait(lambda: host_msgs()[-2:] == ["mouse:10.00%,10.00%", "click:double"]), "two quick clicks = double click: " + str(host_msgs()[-3:]))
# right click
c.mouse_button("r", True); c.mouse_button("r", False)
ok(wait(lambda: host_msgs()[-1] == "click:right"), "right click")
# drag
c.mouse_move(0.2, 0.2); c.mouse_button("l", True); c.mouse_move(0.3, 0.25); c.mouse_move(0.5, 0.5); c.mouse_button("l", False)
ok(wait(lambda: host_msgs()[-1].startswith("drag:20.00%,20.00%>") and host_msgs()[-1].endswith("50.00%,50.00%")), "drag path: " + host_msgs()[-1])
cmd = host_msgs()[-1]; ok(P.parse_drag(cmd[5:], 1000, 1000)[0] == (200, 200), "the PC understands the drag command")
# keys
for vk, d in ((0x11, True), (0x43, True), (0x43, False), (0x11, False)): c.key(vk, 0, False, d)
for vk in (0x48, 0x49): c.key(vk, 0, False, True); c.key(vk, 0, False, False)
c.key(0x0D, 0, False, True)
ok(wait(lambda: host_msgs()[-1] == "keys:ctrl+c h i enter"), "keys batch into one shortcut message: " + host_msgs()[-1])
P.parse_keys(host_msgs()[-1][5:])
c.wheel(0, -120); c.wheel(0, -120)
ok(wait(lambda: host_msgs()[-1] == "keys:down*6"), "wheel becomes arrow presses: " + host_msgs()[-1])
c.command("lock:hold:60"); ok(wait(lambda: host_msgs()[-1] == "lock:hold:60") and ev[-1][0] == "result", "commands pass straight through")
c.set_quality(1920, 70, 5); ok(wait(lambda: host_msgs()[-1] == "stream:on:high"), "quality preset -> stream preset")
c.close(); ok(wait(lambda: host_msgs()[-1] == "stream:off"), "stream off when closing")
print("classic OK")
