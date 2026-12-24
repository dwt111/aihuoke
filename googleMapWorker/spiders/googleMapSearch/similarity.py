# -*- coding: utf-8 -*-
# @Time : 2026/6/23 10:52

"""
公司名称相似度计算器 v2

全球覆盖：中东、东亚、东南亚、欧美、南亚、非洲、独联体
核心能力：
  1. 法律实体后缀去除（60+ 国家）
  2. 中文拼音映射（华为 ↔ HUAWEI）
  3. 缩写展开（THY ↔ Turkish Airlines）
  4. 多维度加权相似度
"""
import json
import re
from difflib import SequenceMatcher
from loguru import logger

# 可选依赖
try:
	import jieba
	
	jieba.setLogLevel(jieba.logging.INFO)
	HAS_JIEBA = True
except ImportError:
	HAS_JIEBA = False

try:
	from pypinyin import lazy_pinyin, Style
	
	HAS_PYPINYIN = True
except ImportError:
	HAS_PYPINYIN = False

# ============================================================
# 1. 法律实体后缀库 — 全球覆盖
# ============================================================
LEGAL_ENTITY_SUFFIXES = {
	# ── 独联体 / 中亚（西里尔）──
	"тоо", "жшс", "ае", "шаруа", "қожалық",
	"ооо", "зао", "оао", "пао", "нао", "ип", "ао", "ноу", "фгуп", "гуп", "муп",
	"чуп", "гчуп", "руч",
	"тов", "пат", "прат", "фоп", "дп", "пп",
	"осоо",
	"ҷдмм", "саҳомӣ", "ша", "мм",
	"доуэ", "хдд", "аэ", "мжд",
	
	# ── 欧洲 ──
	"ltd", "plc", "llp", "lp", "cic", "cio",
	"gmbh", "ag", "kg", "ohg", "gbr", "ug", "eg", "ev",
	"sas", "sarl", "sa", "eurl", "sci", "snc", "sca", "sem",
	"srl", "spa", "sapa", "srls",
	"sl", "sc", "cb", "scl", "sal", "slu",
	"bv", "nv", "vo", "cv", "vof", "cvba",
	"bvba", "ebvba", "cvoa",
	"kollektivgesellschaft", "einzelfirma",
	"gesbr", "eer",
	"zoo", "sk", "sj", "se",
	"sro", "ks", "vos",
	"kft", "rt", "zrt", "bt", "kkt",
	"ood", "ad", "et", "kd", "kda",
	"lda", "sgps", "saci",
	"ab", "hb", "kb",
	"ans", "da", "enkeltpersonforetak",
	"aps", "i/s",
	"oy", "oyj", "ky", "osk",
	"teo", "dac", "clc",
	"ae", "ee", "oe", "epe", "ike",
	"doo", "dd",
	"uab", "ou", "sia",
	
	# ── 北美 ──
	"llc", "inc", "corp", "corporation", "incorporated", "company",
	"lllp", "l3c", "pa", "na",
	"ulc", "sencrl",
	
	# ── 墨西哥 / 中美洲 ──
	"de", "cv", "rl", "ac",
	
	# ── 南美 ──
	"ltda", "me", "epp", "ei", "eireli", "slu",
	"sac", "eirl",
	"ca",
	
	# ── 东亚 ──
	"有限公司", "有限责任公司", "股份有限公司", "集团", "有限合伙",
	"普通合伙", "有限", "责任公司", "股份", "总公司", "分公司",
	"科技", "技术", "集团有限", "集团股份",
	"株式会社", "有限会社", "合同会社", "合名会社", "合資会社",
	"주식회사", "유한회사", "유한책임회사", "합명회사", "합자회사",
	"無限公司", "兩合公司", "閉鎖性股份有限公司",
	
	# ── 东南亚 ──
	"pte",
	"sdn", "bhd",
	"จำกัด", "บมจ", "หจก",
	"công", "ty", "tnhh", "cp", "mtv",
	"pt", "persero",
	"limited",
	
	# ── 南亚 ──
	"pvt", "opc", "pvtltd",
	
	# ── 中东 ──
	"fz", "jsc", "bm", "şti",
	# 阿拉伯语法律实体
	"ذات", "المسؤولية", "المحدودة", "شركة", "محدودة",
	"مساهمة", "مغلقة", "تضامن", "التوصية", "البسيطة",
	"مؤسسة", "فردية",
	# 伊朗
	"مسئولیت", "محدود", "سهامی", "تعاونی",
	
	# ── 非洲 ──
	"pty",
	"sae",
	"sarl",
	
	# ── 大洋洲 ──
	# (ltd/pty 已在通用中)
	
	# ── 通用（仅法律实体类型，不含业务描述词）──
	"co",
}

# 正则模式：复合后缀（带标点变体）
LEGAL_ENTITY_PATTERNS = [
	r"有限[责任]*公司$", r"股份有限.*公司$", r"集团[有限]*公司*$",
	r"株式会社$", r"\(주\)$", r"\(유\)$",
	r"\bsp\.\s*z\s*o\.o\.$", r"\bs\.a\.$",
	r"\bs\.a\.\s*de\s*c\.v\.$",
	r"\bfz[\s-]*llc$", r"\bllc$",
	r"\ba\.ş\.$", r"\bltd\.\s*şti\.?$",
	r"\bpvt\.?\s*ltd\.?$",
	r"\binc\.?$", r"\bcorp\.?\.?$", r"\bltd\.?$",
	r"\bco\.?$", r"\bs\.a\.?$", r"\bs\.r\.o\.?$", r"\bs\.r\.l\.?$",
	r"\ba\.s\.?$", r"\bab\.?$", r"\boy\.?$",
	r"\bplc\.?$", r"\bb\.v\.?$", r"\bn\.v\.?$",
	r"\bsdn\.?\s*bhd\.?$", r"\bpte\.?\s*ltd\.?$",
	# 阿拉伯语复合后缀模式
	r"\s*شركة\s+", r"\s*ذات\s+المسؤولية\s+المحدودة$", r"\s*المحدودة$",
	r"\s*مساهمة\s+مغلقة$", r"\s*مؤسسة\s+فردية$",
]

LEGAL_ENTITY_RE = re.compile("|".join(LEGAL_ENTITY_PATTERNS), re.IGNORECASE)

SEPARATOR_RE = re.compile(r"[-/,.&@#+'\"()]")

# ============================================================
# 2. 缩写展开词典（常见公司缩写 → 全称）
# ============================================================
ABBREVIATION_MAP = {
	# 航空
	"thy": "turkish airlines",
	"ba": "british airways",
	"aa": "american airlines",
	"ua": "united airlines",
	"dl": "delta airlines",
	"lh": "lufthansa",
	"af": "air france",
	"klm": "royal dutch airlines",
	"jal": "japan airlines",
	"ana": "all nippon airways",
	# 汽车
	"bmw": "bayerische motoren werke",
	"vw": "volkswagen",
	"gm": "general motors",
	# 科技
	"ibm": "international business machines",
	"hp": "hewlett packard",
	"ms": "microsoft",
	"aws": "amazon web services",
	# 通信
	"att": "american telephone telegraph",
	"teli": "telefonica",
	# 金融
	"hsbc": "hongkong shanghai banking",
	"scb": "standard chartered bank",
	# 能源
	"adnoc": "abu dhabi national oil",
	"aramco": "aramco",  # 不展开，保持原样
	"eni": "entee nazionale idrocarburi",
	"ongc": "oil natural gas corporation",
	# 通用
	"intl": "international",
	"svcs": "services",
	"tech": "technology",
	"mfg": "manufacturing",
	"mgt": "management",
	"dev": "development",
	"eng": "engineering",
	"ind": "industries",
	"grp": "group",
	"hldg": "holding",
	"cons": "construction",
	"comm": "communications",
	"dist": "distribution",
	"log": "logistics",
	"trans": "transport",
	"telecom": "telecommunications",
	"info": "information",
	"elec": "electric",
	"elec": "electronic",
	"chem": "chemical",
	"pharm": "pharmaceutical",
	"auto": "automotive",
	"fin": "financial",
	"ins": "insurance",
	"inv": "investment",
	"cap": "capital",
	"res": "resources",
	"petro": "petroleum",
	"oil": "oil",
	"gas": "gas",
	"steel": "steel",
	"min": "mining",
	"mach": "machinery",
	"equip": "equipment",
	"syst": "systems",
	"sol": "solutions",
	"sov": "sovereign",
}

# ============================================================
# 3. 西里尔 → 拉丁转写映射（俄语/哈萨克语）
# ============================================================
CYRILLIC_TO_LATIN = {
	# 俄语字母
	'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'yo',
	'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm',
	'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
	'ф': 'f', 'х': 'kh', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'shch',
	'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya',
	# 哈萨克语特有字母
	'ә': 'a', 'і': 'i', 'ң': 'n', 'ғ': 'g', 'ү': 'u', 'ұ': 'u',
	'қ': 'k', 'ө': 'o', 'һ': 'h',
}

CYRILLIC_LOWER = ''.join(CYRILLIC_TO_LATIN.keys())
CYRILLIC_UPPER = CYRILLIC_LOWER.upper()
CYRILLIC_ALL = CYRILLIC_LOWER + CYRILLIC_UPPER
CYRILLIC_RE = re.compile(f'[{CYRILLIC_ALL}]+')


def transliterate_cyrillic(text: str) -> str:
	"""西里尔字母转拉丁（俄语/哈萨克语）"""
	result = []
	for ch in text.lower():
		result.append(CYRILLIC_TO_LATIN.get(ch, ch))
	return ''.join(result)


def _contains_cyrillic(text: str) -> bool:
	return bool(CYRILLIC_RE.search(text))


# ============================================================
# 4. 中文 → 拼音映射
# ============================================================
def to_pinyin(text: str) -> str:
	"""中文文本转拼音（无声调，全小写）"""
	if not HAS_PYPINYIN:
		# 退化：逐字符尝试 Unicode 音译
		return _fallback_pinyin(text)
	parts = lazy_pinyin(text, style=Style.NORMAL)
	return " ".join(parts)


def _fallback_pinyin(text: str) -> str:
	"""无 pypinyin 时的退化处理：保留非 CJK 字符"""
	result = []
	for ch in text:
		cp = ord(ch)
		if 0x4E00 <= cp <= 0x9FFF:
			result.append("?")  # 无法转换的 CJK 字符
		else:
			result.append(ch)
	return "".join(result)


# ============================================================
# 4. 预处理
# ============================================================
def preprocess(name: str) -> str:
	"""预处理：统一分隔符、去法律实体后缀、小写"""
	if not name:
		return ""
	
	# 统一分隔符
	name = SEPARATOR_RE.sub(" ", name)
	name = re.sub(r"\s+", " ", name).strip()
	
	# 小写
	name = name.lower()
	
	# 正则去复合后缀
	name = LEGAL_ENTITY_RE.sub(" ", name).strip()
	name = re.sub(r"\s+", " ", name).strip()
	
	return name


def _contains_cjk(text: str) -> bool:
	for ch in text:
		cp = ord(ch)
		if (0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF or
				0x3040 <= cp <= 0x30FF or 0xAC00 <= cp <= 0xD7AF):
			return True
	return False


def _has_cjk_char(text: str) -> bool:
	"""检查是否含汉字（不含日韩）"""
	return any(0x4E00 <= ord(ch) <= 0x9FFF for ch in text)


def _contains_arabic(text: str) -> bool:
	for ch in text:
		if 0x0600 <= ord(ch) <= 0x06FF:
			return True
	return False


# ============================================================
# 5. 分词
# ============================================================
def tokenize(name: str) -> list[str]:
	"""分词 + 去后缀 + 缩写展开"""
	if _contains_korean(name):
		tokens = _tokenize_korean(name)
	elif _contains_japanese(name):
		tokens = _tokenize_japanese(name)
	elif _contains_cjk(name):
		tokens = _tokenize_cjk(name)
	else:
		tokens = name.split()
		tokens = [t for t in tokens if t not in LEGAL_ENTITY_SUFFIXES and len(t) > 1]
	
	# 缩写展开
	expanded = []
	for t in tokens:
		if t in ABBREVIATION_MAP:
			expanded.extend(ABBREVIATION_MAP[t].split())
		else:
			expanded.append(t)
	
	return expanded


def _contains_korean(text: str) -> bool:
	return any(0xAC00 <= ord(ch) <= 0xD7AF for ch in text)


def _contains_japanese(text: str) -> bool:
	return any(0x3040 <= ord(ch) <= 0x30FF for ch in text)


def _tokenize_korean(text: str) -> list[str]:
	"""韩文分词：按空格分割后去后缀，韩文词通常已由空格分隔"""
	# 先去后缀
	cleaned = text
	for suffix in sorted(LEGAL_ENTITY_SUFFIXES, key=len, reverse=True):
		if suffix in cleaned:
			cleaned = cleaned.replace(suffix, " ")
	cleaned = re.sub(r"\s+", " ", cleaned).strip()
	
	# 按空格分割，过滤短词
	tokens = [w for w in cleaned.split() if len(w) > 1 and w not in LEGAL_ENTITY_SUFFIXES]
	return tokens


def _tokenize_japanese(text: str) -> list[str]:
	"""日文分词：去除后缀后保留片假名/平假名/汉字块"""
	# 先去后缀
	cleaned = text
	for suffix in sorted(LEGAL_ENTITY_SUFFIXES, key=len, reverse=True):
		if suffix in cleaned:
			cleaned = cleaned.replace(suffix, " ")
	cleaned = re.sub(r"\s+", " ", cleaned).strip()
	
	# 提取连续日文块
	tokens = re.findall(
		r'[a-zA-Zа-яА-ЯёЁәіңғүұқөһ]{2,}|[\u4e00-\u9fff\u3040-\u30ff]{2,}',
		cleaned
	)
	return tokens


def _tokenize_cjk(text: str) -> list[str]:
	"""CJK 分词：jieba 优先，退化时按字符切词"""
	# 先去掉后缀
	cleaned = text
	for suffix in sorted(LEGAL_ENTITY_SUFFIXES, key=len, reverse=True):
		if suffix in cleaned:
			cleaned = cleaned.replace(suffix, " ")
	cleaned = re.sub(r"\s+", " ", cleaned).strip()
	
	if not cleaned:
		return []
	
	if HAS_JIEBA:
		words = list(jieba.cut(cleaned))
		# 过滤停用级别的短词和纯标点
		return [w.strip() for w in words if w.strip() and len(w.strip()) > 1
		        and w.strip() not in LEGAL_ENTITY_SUFFIXES]
	
	# 退化：提取连续 CJK 块和拉丁词
	return re.findall(
		r'[a-zA-Zа-яА-ЯёЁәіңғүұқөһ]{2,}|[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]{2,}',
		cleaned
	)


# ============================================================
# 6. 跨语言对齐层：中文→拼音→拉丁比较
# ============================================================
def get_cross_lingual_tokens(text: str) -> list[str]:
	"""
	获取跨语言 token：
	- 含中文 → 中文 token + 拼音 token（逐词 + 合并）
	- 含西里尔 → 原始 token + 拉丁转写 token
	- 纯拉丁 → 直接返回 token
	"""
	base_tokens = tokenize(text)
	extra = []
	
	if _contains_cjk(text) and not _contains_korean(text) and not _contains_japanese(text):
		# 中文：逐 CJK token 做拼音合并（华为→huawei），再加全合并
		cjk_tokens = tokenize(text)
		for tok in cjk_tokens:
			if _has_cjk_char(tok):
				py = to_pinyin(tok).split()
				py = [w for w in py if w != "?" and len(w) > 0]
				if py:
					merged = "".join(py)
					if len(merged) > 1:
						extra.append(merged)
				extra.extend(py)
		
		# 全合并
		pinyin_str = to_pinyin(text)
		pinyin_words = [w for w in pinyin_str.split()
		                if w not in LEGAL_ENTITY_SUFFIXES and len(w) > 1 and w != "?"]
		if len(pinyin_words) >= 2:
			extra.append("".join(pinyin_words))
	
	if _contains_cyrillic(text):
		# 西里尔：加拉丁转写版本
		latin = transliterate_cyrillic(text)
		latin_tokens = [w for w in latin.split() if len(w) > 1
		                and w not in LEGAL_ENTITY_SUFFIXES]
		extra.extend(latin_tokens)
	
	return base_tokens + extra


# ============================================================
# 7. 相似度计算
# ============================================================
def token_set_similarity(tokens_a: list[str], tokens_b: list[str]) -> float:
	"""Jaccard 集合相似度"""
	if not tokens_a or not tokens_b:
		return 0.0
	set_a, set_b = set(tokens_a), set(tokens_b)
	inter = set_a & set_b
	union = set_a | set_b
	return len(inter) / len(union) if union else 0.0


def sequence_similarity(text_a: str, text_b: str) -> float:
	"""字符序列相似度"""
	if not text_a or not text_b:
		return 0.0
	return SequenceMatcher(None, text_a, text_b).ratio()


def token_sort_similarity(tokens_a: list[str], tokens_b: list[str]) -> float:
	"""排序后序列相似度（消除词序影响）"""
	return sequence_similarity(" ".join(sorted(tokens_a)), " ".join(sorted(tokens_b)))


def best_token_match_ratio(tokens_a: list[str], tokens_b: list[str]) -> float:
	"""双向最优 token 匹配率"""
	if not tokens_a or not tokens_b:
		return 0.0
	scores = []
	for ta in tokens_a:
		scores.append(max(SequenceMatcher(None, ta, tb).ratio() for tb in tokens_b))
	for tb in tokens_b:
		scores.append(max(SequenceMatcher(None, tb, ta).ratio() for ta in tokens_a))
	return sum(scores) / len(scores)


# ============================================================
# 8. 权重配置
# ============================================================
WEIGHTS = {
	"token_set": 0.35,
	"token_sort": 0.20,
	"best_token_match": 0.30,
	"sequence": 0.15,
}


def calculate_similarity(name_a: str, name_b: str) -> dict:
	"""
	计算综合相似度，支持跨语言（中文↔英文、西里尔↔拉丁）

	策略：
	- 同语言：用原始 token 计算
	- 跨语言：检测到不同书写体系时，把拼音/转写 token 合并进主 token
	"""
	# logger.info(f"比较: [{name_a}]  vs  [{name_b}]")
	
	cleaned_a = preprocess(name_a)
	cleaned_b = preprocess(name_b)
	# logger.debug(f"预处理后: [{cleaned_a}]  vs  [{cleaned_b}]")
	
	tokens_a = tokenize(cleaned_a)
	tokens_b = tokenize(cleaned_b)
	
	# 跨语言 token（含拼音合并 + 西里尔转写）
	cross_a = get_cross_lingual_tokens(cleaned_a)
	cross_b = get_cross_lingual_tokens(cleaned_b)
	
	# 检测是否为跨书写体系（基于 token 而非原始文本）
	is_cross_script = _is_cross_script_tokens(tokens_a, tokens_b)
	
	if is_cross_script:
		# logger.debug("检测到跨书写体系，使用跨语言 token 为主")
		# 跨语言场景：用 cross tokens 作为主 token
		final_a = cross_a
		final_b = cross_b
	else:
		# 同语言场景：用原始 token
		final_a = tokens_a
		final_b = tokens_b
	
	# logger.debug(f"Tokens A: {final_a}")
	# logger.debug(f"Tokens B: {final_b}")
	
	scores = {
		"token_set": token_set_similarity(final_a, final_b),
		"token_sort": token_sort_similarity(final_a, final_b),
		"best_token_match": best_token_match_ratio(final_a, final_b),
		"sequence": sequence_similarity(cleaned_a, cleaned_b),
	}
	
	total = sum(scores[k] * WEIGHTS[k] for k in WEIGHTS)
	
	if total >= 0.85:
		verdict = "同一公司（高置信度）"
	elif total >= 0.70:
		verdict = "可能是同一公司（需人工确认）"
	elif total >= 0.50:
		verdict = "可能有关联但不完全匹配"
	else:
		verdict = "不同公司"
	
	result = {
		"name_a": name_a,
		"name_b": name_b,
		"tokens_a": tokens_a,
		"tokens_b": tokens_b,
		"cross_a": cross_a,
		"cross_b": cross_b,
		"final_a": final_a,
		"final_b": final_b,
		"is_cross_script": is_cross_script,
		"scores": {k: round(v, 4) for k, v in scores.items()},
		"weights": WEIGHTS,
		"total_score": round(total, 4),
		"verdict": verdict,
	}
	
	# logger.info(f"综合得分: {total:.4f} → {verdict}")
	return result


def _is_cross_script_tokens(tokens_a: list[str], tokens_b: list[str]) -> bool:
	"""基于 token 检测是否跨书写体系（去除了法律实体后缀后的实际内容词）"""
	if not tokens_a or not tokens_b:
		return False
	
	scripts_a = _detect_scripts(" ".join(tokens_a))
	scripts_b = _detect_scripts(" ".join(tokens_b))
	
	cross_scripts = {"cjk", "cyrillic", "arabic", "korean", "japanese"}
	a_cross = scripts_a & cross_scripts
	b_cross = scripts_b & cross_scripts
	
	# 一方有跨脚本字符，另一方没有
	if bool(a_cross) != bool(b_cross):
		return True
	# 两方都有但不同体系
	if a_cross and b_cross and a_cross != b_cross:
		return True
	return False


def _detect_scripts(text: str) -> set:
	"""检测文本包含的书写体系"""
	scripts = set()
	for ch in text:
		cp = ord(ch)
		if 0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF:
			scripts.add("cjk")
		elif 0xAC00 <= cp <= 0xD7AF:
			scripts.add("korean")
		elif 0x3040 <= cp <= 0x30FF:
			scripts.add("japanese")
		elif 0x0400 <= cp <= 0x04FF or cp in CYRILLIC_TO_LATIN:
			scripts.add("cyrillic")
		elif 0x0600 <= cp <= 0x06FF:
			scripts.add("arabic")
		elif 0x0041 <= cp <= 0x007A:
			scripts.add("latin")
	return scripts


def _cross_lingual_score(
		cross_a: list[str], cross_b: list[str],
		tokens_a: list[str], tokens_b: list[str]
) -> float:
	"""
	跨语言得分：综合 set overlap 和 best_token_match
	解决拼音/转写匹配时 Jaccard 被稀释的问题
	"""
	if not cross_a or not cross_b:
		return 0.0
	
	# 方案1: Jaccard set similarity（严格匹配）
	s1 = token_set_similarity(cross_a, tokens_b)
	s2 = token_set_similarity(cross_b, tokens_a)
	s3 = token_set_similarity(cross_a, cross_b)
	jaccard = max(s1, s2, s3)
	
	# 方案2: best_token_match（宽松匹配，解决 union 稀释）
	# 对 cross_a 中的每个 token，找 cross_b 中最相似的
	match_scores = []
	for ta in cross_a:
		best = max(SequenceMatcher(None, ta, tb).ratio() for tb in cross_b)
		match_scores.append(best)
	# 反向也做
	for tb in cross_b:
		best = max(SequenceMatcher(None, tb, ta).ratio() for ta in cross_a)
		match_scores.append(best)
	best_match = sum(match_scores) / len(match_scores) if match_scores else 0.0
	
	# 综合两个方案：优先用 best_match（对跨语言更友好），Jaccard 作为辅助
	# 如果 best_match > 0.9（几乎完全匹配），直接用它
	if best_match > 0.9:
		return best_match
	# 否则取两者加权平均
	return 0.7 * best_match + 0.3 * jaccard


# ============================================================
# 9. 输出
# ============================================================
def print_result(result: dict):
	print("\n" + "=" * 65)
	print(f"  公司A: {result['name_a']}")
	print(f"  公司B: {result['name_b']}")
	print("-" * 65)
	print(f"  Tokens A: {result['tokens_a']}")
	print(f"  Tokens B: {result['tokens_b']}")
	if result.get("cross_a") != result.get("tokens_a") or \
			result.get("cross_b") != result.get("tokens_b"):
		print(f"  跨语言 A: {result['cross_a']}")
		print(f"  跨语言 B: {result['cross_b']}")
	print("-" * 65)
	for metric, score in result["scores"].items():
		weight = result["weights"][metric]
		weighted = score * weight
		print(f"  {metric:20s}  得分: {score:.4f}  权重: {weight:.2f}  加权: {weighted:.4f}")
	print("-" * 65)
	print(f"  综合得分: {result['total_score']:.4f}")
	print(f"  判定结果: {result['verdict']}")
	print("=" * 65)
	
	
def score_main(dataList):
	resList = []
	for data in dataList:
		keyword = data["search_key"]
		com_name = data["company"]
		result = calculate_similarity(keyword, com_name)
		total_score = result["total_score"]
		data["score"] = total_score
		resList.append(data)
	if len(resList) >= 1:
		result = max(resList, key=lambda x: x['score'])
		score = result["score"]
		# print(json.dumps(result, ensure_ascii=False, indent=4))
		if score >= 0.6:
			return result
		return None
	else:
		return None


if __name__ == "__main__":
	dataList = [
		{
			"company": "VPĐD - CÔNG TY TNHH INFINITY LOGISTICS",
			"detailUrl": "https://www.google.com/maps/place/VP%C4%90D+-+C%C3%94NG+TY+TNHH+INFINITY+LOGISTICS/data=!4m7!3m6!1s0x3169cb82a85d38fb:0x9771bec7b534afb4!8m2!3d15.3725524!4d108.7693759!16s%2Fg%2F11z5_32pqn!19sChIJ-zhdqILLaTERtK80tce-cZc?authuser=0&amp;hl=zh-CN&amp;rclk=1",
			"search_key": "CÔNG TY TNHH INFINITE WEALTH LOGISTICS",
			"search_key_country_code": "220"
		},
		{
			"company": "Infinity Logistics Company Ltd.",
			"detailUrl": "https://www.google.com/maps/place/Infinity+Logistics+Company+Ltd./data=!4m7!3m6!1s0x31752549587fc6dd:0xc3429fe848fe9e31!8m2!3d10.7724763!4d106.7551207!16s%2Fg%2F11tsd16r4l!19sChIJ3cZ_WEkldTERMZ7-SOifQsM?authuser=0&amp;hl=zh-CN&amp;rclk=1",
			"search_key": "CÔNG TY TNHH INFINITE WEALTH LOGISTICS",
			"search_key_country_code": "220"
		},
		{
			"company": "CÔNG TY TNHH TIẾP VẬN HÀNG HẢI QUỐC TẾ INFINITE (INFINITE ILS CO., LTD)",
			"detailUrl": "https://www.google.com/maps/place/C%C3%94NG+TY+TNHH+TI%E1%BA%BEP+V%E1%BA%ACN+H%C3%80NG+H%E1%BA%A2I+QU%E1%BB%90C+T%E1%BA%BE+INFINITE+%28INFINITE+ILS+CO.,+LTD%29/data=!4m7!3m6!1s0x29cc7d78b27e2297:0xcf99ae13a7a88072!8m2!3d10.7766784!4d106.684422!16s%2Fg%2F11y3s0ck_1!19sChIJlyJ-snh9zCkRcoCopxOumc8?authuser=0&amp;hl=zh-CN&amp;rclk=1",
			"search_key": "CÔNG TY TNHH INFINITE WEALTH LOGISTICS",
			"search_key_country_code": "220"
		},
		{
			"company": "Công Ty TNHH Infinite",
			"detailUrl": "https://www.google.com/maps/place/C%C3%B4ng+Ty+TNHH+Infinite/data=!4m7!3m6!1s0x317525d519f4da35:0xb6a4096504274012!8m2!3d10.7135362!4d106.7327218!16s%2Fg%2F11gw3bhdl4!19sChIJNdr0GdUldTEREkAnBGUJpLY?authuser=0&amp;hl=zh-CN&amp;rclk=1",
			"search_key": "CÔNG TY TNHH INFINITE WEALTH LOGISTICS",
			"search_key_country_code": "220"
		},
		{
			"company": "Hoxton Consulting (Vietnam) Co. Ltd",
			"detailUrl": "https://www.google.com/maps/place/Hoxton+Consulting+%28Vietnam%29+Co.+Ltd/data=!4m7!3m6!1s0x3175298f380a94df:0x5c118ca9ca94a835!8m2!3d10.8045242!4d106.7092891!16s%2Fg%2F11j0hmqw59!19sChIJ35QKOI8pdTERNaiUyqmMEVw?authuser=0&amp;hl=zh-CN&amp;rclk=1",
			"search_key": "CÔNG TY TNHH INFINITE WEALTH LOGISTICS",
			"search_key_country_code": "220"
		}
	]
	score_main(dataList)
	



