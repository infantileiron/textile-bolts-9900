PROFILE = {
    "title": "绷幕器材间·巡演底衬布卷借用索引",
    "summary": "九人巡演后勤组为剧场补领底衬布卷。供方陆续回传布卷尺寸、换库和撤销事件，师傅需要按实物宽度、下个装台时段及车库分配本次借用。",
    "direction": "增量索引、乱序事件与版本回滚",
    "object": "舞台布景底衬整卷",
    "outcome": "可交接的布卷候选和可追溯占用时段",
    "workflow": [
        "07:50 接收 backing_feed_06.json 的布卷上线和属性变动。",
        "08:05 以黑色斜纹、宽 145 厘米、可用长 15 米查找 10:00–11:00 底衬。",
        "08:10 后台登记一笔早到晚达的旧事件，仅留其拒收理由。",
        "08:15 将 BT-104 撤离，并验证较旧的上架记录无法复活。",
        "08:20 若新投影切换涉及坏数据，将读取指针拨回前一索引水位。",
        "08:30 再核已撤与已借布卷仍不可借，将本班候选交给装台组。",
    ],
}


def observation(seq, color, weave, width, length, depot):
    return {"seq": seq, "color": color, "weave": weave, "width_cm": width, "length_m": length, "depot": depot}


def bolt(key, revisions, status="active", holds=()):
    return {"id": key, "source_seq": revisions[-1]["seq"], "status": status,
            "revisions": list(revisions), "holds": list(holds)}


RECORDS = [
    bolt("BT-101", [observation(1, "black", "twill", 160, 21, "stage-west"),
                    observation(7, "black", "twill", 160, 17, "stage-west")]),
    bolt("BT-102", [observation(3, "black", "twill", 150, 16, "stage-east")],
         holds=[{"ticket": "deck-9", "start": 600, "end": 645}]),
    bolt("BT-103", [observation(4, "gray", "plain", 180, 30, "stage-west")]),
    bolt("BT-104", [observation(2, "black", "twill", 150, 15, "stage-west")]),
    bolt("BT-105", [observation(5, "black", "twill", 160, 19, "stage-east")]),
]
POLICY = {"checkpoint": 7, "depot_order": ["stage-west", "stage-east"]}
OTHER_POLICY = {"checkpoint": 5, "depot_order": ["stage-east", "stage-west"]}
DEMOS = [
    ({"text": "black twill", "width_cm": 145, "length_m": 15, "start": 600, "end": 660}, "BT-104"),
    ({"text": "black twill", "width_cm": 145, "length_m": 17, "start": 600, "end": 660}, "BT-101"),
    ({"text": "gray plain", "width_cm": 160, "length_m": 30, "start": 650, "end": 660}, "BT-103"),
    ({"text": "gold twill", "width_cm": 140, "length_m": 15, "start": 600, "end": 660}, None),
]
COMMANDS = {
    "index_event": "应用一条包含生产者版本的上架、改尺或永久撤卷事件。",
    "set_checkpoint": "切换可搜索投影的源水位，保留当前撤卷和占用保护。",
    "reserve_bolt": "在布卷上锁定一段班次，该时间内仅此票可借。",
    "release_bolt": "按原工单号解除占用。",
}
