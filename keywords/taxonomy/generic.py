"""Generic product-review problem taxonomy.

This taxonomy is intentionally human-maintained. New domains should come from
LLM suggestions plus manual confirmation, not from automatic writes.
"""

PROBLEM_DOMAINS = {
    "触屏功能": ["触摸屏", "触屏", "触控", "touchscreen", "touch screen", "touch"],
    "保暖性能": ["保暖", "不保暖", "冻", "freeze", "cold", "warm", "不热", "冰凉"],
    "尺码版型": ["偏小", "太小", "too small", "偏大", "too big", "尺码", "size", "松紧", "紧绷"],
    "松紧度": ["过紧", "太紧", "紧绷", "tight", "snug", "松", "loose", "勒腿", "勒", "开口"],
    "手指长度": ["手指", "fingers", "finger", "指套", "指尖", "thumb", "拇指"],
    "耐用性": ["破", "洞", "hole", "开线", "thread", "磨损", "破损", "broken", "撕裂"],
    "内衬结构": ["内衬", "lining", "脱落", "外翻", "pull out", "inside out", "分层"],
    "防水性": ["防水", "water", "wet", "湿", "雪", "snow", "damp", "不防水"],
    "品控/错发": ["不一致", "不同", "different", "brand", "品控", "defect", "发错"],
    "厚度灵活性": ["太厚", "笨重", "bulky", "太薄", "thin", "不灵活", "厚重"],
    "异味": ["气味", "smell", "odor", "异味", "臭"],
    "起球掉毛": ["起球", "掉毛", "pilling", "fuzz", "lint"],
    "面料材质": ["面料", "材质", "fabric", "material", "粗糙", "硬", "软", "柔软", "薄", "厚", "扎", "刺", "痒"],
    "透气性": ["透气", "闷热", "闷", "breathable", "散热", "排汗"],
    "剪裁设计": ["剪裁", "版型", "设计", "裁剪", "缝线", "cut", "fit", "shape", "裆部", "腰部", "臀部"],
    "成分标签": ["成分", "棉", "聚酯", "标签", "虚假", "假冒", "仿冒", "fake", "spandex", "cotton"],
    "弹性": ["弹性", "弹力", "stretch", "elastic", "伸缩", "回弹"],
    "支撑性": ["支撑", "support", "承托", "兜", "下垂"],
    "舒适度": ["舒适", "comf", "舒服", "磨", "摩擦", "chafe", "摩擦感"],
}

CLUSTER_LABELS = {
    "触屏功能": "触屏功能异常",
    "保暖性能": "保暖性能不足",
    "尺码版型": "尺码版型问题",
    "松紧度": "松紧度不适",
    "手指长度": "手指长度问题",
    "耐用性": "耐用性差",
    "内衬结构": "内衬结构问题",
    "防水性": "防水性差",
    "品控/错发": "品控/错发",
    "厚度灵活性": "厚度/灵活性问题",
    "异味": "异味问题",
    "起球掉毛": "起球掉毛",
    "面料材质": "面料材质问题",
    "透气性": "透气性差",
    "剪裁设计": "剪裁设计问题",
    "成分标签": "成分/标签问题",
    "弹性": "弹性不足",
    "支撑性": "支撑性不足",
    "舒适度": "舒适度问题",
}

DEFAULT_CLUSTER = "其他品质问题"
