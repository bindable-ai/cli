"""The wording check: words and names that must not appear in this repository.

Run by ``tests/test_wording.py`` over every file, every commit message and the
branch name, and by ``scan.py`` over every built archive.

The denied words are held only as SHA256 fingerprints of their lower-case form, so
this public file does not spell them out. A word is checked as a whole token
(letters and digits, joined by ``-`` or ``_``), every run of a joined
token's parts, and every pair of neighbouring tokens. The shapes below are
checked as they are written.

To check a candidate word: ``python release/wording.py WORD``.
"""

from __future__ import annotations

import hashlib
import re
import sys
from collections.abc import Iterator

DENIED = frozenset({
    "01b981e0793b459972ffba244e8a72ca6342d1260678930fb3716ab4b324d05c",
    "0304c8fca55d70e2c9bd297e92b58696cf690dfcb0290b7c80b61962b239da91",
    "0365f5c7ad493dcaa9df17b5031b08eb0ddfa9e8615ba894d7a4e7e47577d9e8",
    "04a69d7589481ca8ffae5d3975435881388c76c8e5b9597871173cc630dfb914",
    "05428bbde21a2b48f0c361d4969069440a87ddfe92a85c551ec549305964031b",
    "0bf474896363505e5ea5e5d6ace8ebfb13a760a409b1fb467d428fc716f9f284",
    "0c7a1ebb7ec2cd814f296a0179e3fdf3cdb05e8cee8e0846fee81f44ee7d2b3b",
    "0deeb8fa1dbbee4c0dbe7f5e3c9183940139f26d22797ee8ab07c00557a4c2ff",
    "100b857139d166565b7aba300657dbfb52e057509c4cbf04bd0d2a12fd081f4e",
    "10284913465eb70a54d2d04b06fb3e2c33baab8a15cb4307721cae0e7b546650",
    "112bcac13dc8c5bf2b1d38f6775b1931e1bb8b395a68c0b4299225e35e026c81",
    "13aef4be6435348e3ac32c9e2724fafdf43c8d5ae20397ecc093876d0ddf5d36",
    "15069dcf801bf60c446e4be992dda9e9a8309da88685987e07c8685ea2228d8f",
    "156c9d0789960944052551289513e94c738cddf8c9c3b937e623f01120541167",
    "156e0b33d9ddc6b29a17b5119cd5cc875a9654c98dace2cd1cf09ddc60a4375e",
    "16bdd7451e20a9b0eee4eb372a3bca5611b1be57cec032ed3d0b77fbea407258",
    "1778c18dae333801b9354b99b84dedb005dddb228e2bdb1a6d81016d4ca2c819",
    "1db4db67e367c193cd016ffa32db39d526e9e1a25d98c12574b1f8b7fd899a91",
    "1e97233a2f70cc1066afe791e6326b40bc0123fee4105911cbd0dc528582281f",
    "1f9ee9f332c9bdf4c8ad571c641e65e228e034f8eaecbaa7deccad248d0af5b6",
    "24e26ff08b0d16f63ec7702ca6baa4ae942188fbd49484443d50e7d2519809c9",
    "27f6bd90fe7bdb302495d31830da1ce66c2fc2efdcae08a90cf59ccd517db115",
    "2c638c7ea96edc815410f62a5639f5c38602eacbefceb5fd37413baa436a9b84",
    "2c65350b6d20004ca61b3bccb09fa8802d735689a3b9ea3c3c9c2a71f795cad5",
    "318f9f812b9e89ec3bd948c00afc751749a5a275b3a709436288da62f4cb36fb",
    "32f6f4acf9e5dab82fb49967692d47b33fb1ffc576f46c707b400119a7673a6f",
    "34c7f9cd7acadb3c032bf1f758f9fd1db33a80160f42b582eb29b282354ec050",
    "3833805edd07ce5ae48e664d174e323de9631592a4361808b65fad6fa4b55610",
    "39441988d8ada3c9f86d227d66e483d18f7f590b642c708e9c5afcda3d07a282",
    "396ab00f5fe243c9b931de75d5323b1415811727896a73b564fd361c5fe677a8",
    "3a0a294805260478ffc70539e0e66ef13d08212e1b8e4a52a64951aa25656963",
    "3b732ce6764cf0bc0cb7915aa3791385efbdb78384bbedf7c7e3989bec9bb839",
    "3bb96320c5653277da52ba6ad31e2ba6926222112dffcdc6bb64b7028748148b",
    "3f708bb2f375d63246c21385996bea69cafefa8e23de444dbd90438836a566a7",
    "40f1f4e0d1309090508062175278ba994be66451595de5990566bc88f849eeeb",
    "4af92e62767455e983f92bb6eb455a0686172fa14735ee3678d8bd35856468e9",
    "4c03aae7f7d681064edd807788ffbf2a94202b91adb5b0794f4cb333569de60b",
    "4cd6b391db6a118bee1f6efec6f372068ce7445aeba54ee9513bd2e122941a90",
    "4ea5ee68fea05586106890ded5733820bb77d919cda27bc4b8139b7cd33b8889",
    "4fee5c10b7ac1409db6a6166186e24c8131c9670cab5adb99534549bc99066b3",
    "5192756a4facc49108ca9218d1d59fcbae21c5bb7b850a7fc62e96c04c85a0f5",
    "53e47b01a5f3d2324b139b96d4dd3de919796721196f0e2f69401da93dff0570",
    "60ff5c48dc5e73ea441ff605084b8ae93ce36252412c614419dd49fdd9912289",
    "6678e17596db1f3407bca4b3d42bee2d98dd9502387df9ea2ae8a26f1ce2a92a",
    "67da746ce295bbfe3f370493b0beae0f8a16d31666763c5b63ef23583c49f0a6",
    "691b8f88c06cb8b4d0b742db2f4f161567d51c3d3f174c06f534cf8ed539c8a1",
    "6a1105f013e4474f3cf2cd082f79c2edc93fa903bc48c06f91eb288536e24838",
    "6e749f0d99c77cfcaceb6a549932a3cab6e591b1909485fcd8a2649209c8fac9",
    "6f00636aea56e488b347e669f6e00f95b4c57814af366667e23b6a7837758eac",
    "6fab91a48aa12ac794bf380d88bcb99531c2933a7d17ec896066f11ad99a69a9",
    "712eaadf5e9e70a620f5a6354aff2c80ea1ae0a87473d86a8b94ac40096a745d",
    "730329784b06e3b2457e29b1b88cc0c8998cd8861501ed40c319d0cc4aa40443",
    "7691b686d832b3d856fe89b304903f138eaa4edfdf0986102390efc9108628c4",
    "7916227401d53e73ade10fc8a619175d9df6d4649b77b1b3ad2134c7b62003fe",
    "7a6d213d80d49a3e270ae9fce9a620eecda80c7614e445a0a02d9ecd0fac8d7e",
    "7d1dc9e2f3ad7b7f5961964bf2f8fdec8e810c8a868457d30db213a4edc0d8f6",
    "7e7d6010b7975239a88fce03d2d111c199754f615c39a1ad4eeca2228a02a80d",
    "7f9fdddd9f36d64fb7bf528565803eb458b0372624c8bdcede632cbef63ed5f5",
    "80b9b15c11f5dad20f0b594b6d803c651f259f9ddda34d0feea48b1238d3edff",
    "8109762437cce0589a756d227929415dfd99c9f01a3668fb6cb692b34f01be82",
    "8132a5b7cdad9ce87c50b115749188908bc53fd03ddf2d494b4f3b993fd54507",
    "82d5376cea429a416a0342644262163d7f30fe5ea5288f264af41501a661fe96",
    "830c85d51a9499ee1262db1f367a461d7a2c83c4f9908dda9c7f021d734c868e",
    "84275dbe36214458349c6452a92e87e4723451b594c4eb3b8d58c3268c8502b3",
    "85e47392b87a20f2bd8780752103b91848fd6ed2d05c66e5e37c821b7bf22c46",
    "862804694a24a3212473c56ed0647fa41482b49e15630b6a4b64b5d767a926c4",
    "902f3c9c3dbe0c363bc95a161f39bfbc17917f96d045a9f60237a97a3e1ec8cc",
    "9187cc2ac5a333586e362771e398fc2cefe2170ffc0360ae300e3f43623d2c67",
    "920fe17ee13b7f55973f769234a12eea2f059f1e679d1fc0e29dbc23d232445d",
    "946eed414ceab35840acbcbf6b99ab90451046d57154ce22097c57d9da52b3b0",
    "95d4286efc07bc07f0ad786c7086d1e9d6b102f1fe079d228ff5d6359ca16e08",
    "9c342e4b29e44af5fd9da0b51c7f7890cc2651139ad451709cd251059ee9e28d",
    "9d2c2dbc00a5a93e5a90f0c797161c44a606147d25674da344f1af2eba04c624",
    "a28624af9ed124e66a974f20830a9595127a54981c341bb202a1db92885b5d05",
    "a45ca25265039b53e9f78892170200af0654e05a28bb231a24c292803e43b837",
    "a61808fe40feb8b3433778bbc2ececcaa47c8c47fc1657f054c239efd3f0e984",
    "a74e503354fdd464eff1440f72fa800dcd9f4e24aa7778fd4cc02d4cde120437",
    "a8fa1619c2a70e733823eb2846a604edff49d4166f924136b61b63591006e66b",
    "aa0c2fabe79d9d2de42e2a70f57d8eeb7b36c2d67e87cfa40710a91f4295c8e7",
    "af37ee4a8724640c70a86c717fcf7e83f2a7c74ba87cd0197d363efe6b4424a2",
    "b148c7a390490cb51f31f0f3b23147f6388cd4d87d2b74e6e333a79eff0f90d8",
    "b2c94ef2af39663213fc7973da087000dc8edec92255e3f4152472ddf829c9ad",
    "b320492c518dc02e750a8f91d01fd6c98cda8c5047490c4a7e516c0c9b221bb8",
    "b7ee6c7c27b73f390f73d4d2384034ba186da982aa5a190c6783ca19f4995ad3",
    "b87b274f103e28c7c06aa8f4855d038f5ec8feb0dfe5e9646f27b21884de0736",
    "bf481a96d563128328e66e0306ab8f210a65f901c3da651d1440fc88cd3db76e",
    "c032d87b14925f326903c890af27ecce48a1a8a8d1a5cede07ec2eeb7f020676",
    "c0b89229a1cf6f2d56f9c1853f18d81fbc5cce8978600975059f07818d0e5a3f",
    "c5cc3d4db2a97c66c42111f6c9f859c3ec5be5ed4c0c9ee6b8e6ba1a9c32d21f",
    "c6c94acd75ba8d8f7fae9ca5bb7bfad312d3462123eabfea93dd894df0ce2343",
    "c8e8f6853d98cda1f93167c303dcb53d1eb96b2230d9b59ddd0f491a771a911b",
    "c9d8589fabfff84ebdd9a94e648085ad202f320a5adf81c8c108c4d8d0cf8885",
    "cb767729b1d40caf44a4476293e967b48358989028d600104d0a23d2f6b31d2c",
    "cc3d472c7194f9c3c793c328371d6e9b5df4071c13d6b51235b9c4b7d08682ee",
    "ccb86efd4aa8270559c8534a5e7bfafa81494fe11961d343dd80c5afd6c8dcb6",
    "ccc907f7263460665a7a54cefdc6d92d2e1cf47fe49a69edcf1969a33733c2f3",
    "cdbc26e796a78500a1bd2458f0612417a5a6bf55d4abe4624481cfb6ee18bbcd",
    "ce778898527b8f3ea7a6adad643125b9b2098d0b78356f7e48fca745933df3e9",
    "d13b6a980738c14ee888a59e36eb53ec4b72dc06b6dd8f5cecd1daa5eca7d944",
    "d5c25afcac94ed9bb1f4e11b78fa2f64bdd98fd540e0d717b2daeec2f0c57971",
    "d7313d6e1a0700848e3b19afc631dd8166928796b30cf259b57eebf37fd3407f",
    "d769004694db8163102adac2869ca5cb892b379bec2aa48baf69f7879ebea3c3",
    "d79d3458a58877cd8e48c18ebaf4c27b9d5c1a9cb5dfbdac769a7a21d8a1022e",
    "d84c566fd89e0f0c413cccec43be6337aaf536c6bd6872f5c4720d2c670471e1",
    "da398dcd0889844a966aa8938a70b44c7f405b072a14aa7b48195434c4e9d3d0",
    "dd1b3c312cf7d816130354452e9629ce39355b0c534129dd26a08cd9a4502ede",
    "dde4599fc340838edd6ff4f88f6c214e805bf5ea91be50d2cf242ef9952a2675",
    "df82c837a506d88c1c4b8020e7a1db5f1b62a5806a44c3204c5a27bc3b5069c8",
    "e7c0a252cbf6463da8411c8c28825af2bea981ec12ce9c999c748dcb2cf4e69a",
    "e7d5cb70b9ed8c4d1b802cb63e758511a24b7f0d36ab4606430894b04c52bd4f",
    "e90a1f8aab91be7eba95d0474f31696f85f2f82cdd68f630eaca8c8ea08f488d",
    "eb1a6bab77bbd76638b22dcbf1ba89b7ac57b2e31d3e0dd896f87f823c87d44f",
    "eb39972ab6f12f18e9f4954f6a365e685bc6e4d18fa354bf0b3eee71ab85dd8b",
    "ebb053a672b2e0419f4d3fb849bcb20a521f95d3b8dc2f1e2493710012e66f85",
    "ebdb8e33d7a7c017f957ad7b1f0b6275884ca114f78fe99ed494c9efd1ce74f9",
    "ecd7a552e84fe72690cbba76d636a4a502f3546eb43062e5e7d693c0a617aa50",
    "ed9f6f25068608efd412958da4dfc19328ca3511251fa6d5f9c42baf230e32f8",
    "f4181aac9132e242d2b43eb6cb4974ae990069f9e152653758148527d66d4fda",
    "f64119bebe74783558f704e1f6eb77ad7c2feeb769f0e7f16bc67cf34f71c2fc",
    "f683252fa0a1a59a7562a9b2f85e6733c656b956680173ec0d683b0077f8e45e",
    "f6d2eb39025e8de5f6eee2334bd8c1e07fdbae15db8b4bf01f524084d3bdc6ca",
    "f7b19cdb044a18102fbb684c6c91def9f94cabfa5e852174a30fb888c21faa25",
    "fced13fb57e85b4b257d8efbfc619a9e6f099d4f5670ee4d37bfcffd23efaa2a",
    "fecfbf894e3e5fdd3a4a01acd346679d594db5e52950521e2dab14a060bd389e",
    "ff63d37a24eac6893b0a1c1bbf7cd98a3ffc9a892172db1d54e73a1677d960d1",
    "ff6ae9919d4177721d4e00298abe8b08c0719a0981be6901377039a358732d3c",
})

# Field names the tool must read to list an agent's Receipts and to sum one
# up (``bindable receipt list`` and ``bindable receipt show``). Allowed by
# decision on 21 Dec 2026; these four only. Every other denied word stays
# denied.
ALLOWED_WORDS = frozenset({"receipt_id", "decided_at", "action_type", "signing_key_id"})

# The public website, the public API, its public staging API (for ``bindable
# config set env staging``), and the hosted MCP Gate. No other host of ours is
# named.
ALLOWED_HOSTS = frozenset({"bindable-ai.com", "api.bindable-ai.com", "staging-api.bindable-ai.com",
                           "mcp.bindable-ai.com"})

SHAPES = {
    "ticket key shape": re.compile(r"\b[A-Z]{2,5}-\d{2,6}\b|\b[A-Z]{2,4}-[A-Z]{2,5}-\d{2,3}\b"),
    "work order shape": re.compile(r"\b[a-z]{2,5}(?:-[a-z0-9]{2,5})+-\d{3}[a-z]?\b"),
    "cloud or private host": re.compile(
        r"\b[a-z0-9.-]+\.(?:azurewebsites\.net|azurecontainerapps\.io|azure\.com"
        r"|cloudapp\.net|internal|local|lan|corp)\b",
        re.IGNORECASE,
    ),
    "IP address": re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
}
HOST = re.compile(r"\b(?:[a-z0-9-]+\.)*bindable-ai\.com\b|\bbindable\.co\b", re.IGNORECASE)
TOKEN = re.compile(r"[a-z0-9]+(?:[-_][a-z0-9]+)*")


def _fingerprint(word: str) -> str:
    return hashlib.sha256(word.encode("utf-8")).hexdigest()


def _candidates(text: str) -> Iterator[tuple[int, str]]:
    previous: tuple[int, str] | None = None
    for found in TOKEN.finditer(text.lower()):
        token, start = found[0], found.start()
        parts = re.split(r"([-_])", token)
        words, joins = parts[0::2], parts[1::2]
        for i in range(len(words)):
            joined = words[i]
            yield start, joined
            for j in range(i + 1, len(words)):
                joined = f"{joined}{joins[j - 1]}{words[j]}"
                yield start, joined
        if previous is not None:
            yield previous[0], f"{previous[1]} {words[0]}"
        previous = (start, words[-1])


def hits(text: str) -> list[tuple[int, str, str]]:
    """Each hit as (line, what, shown). A denied word is not shown, only placed."""
    found: list[tuple[int, str, str]] = []

    def line(at: int) -> int:
        return text.count("\n", 0, at) + 1

    for at, word in _candidates(text):
        if word in ALLOWED_WORDS:
            continue
        if _fingerprint(word) in DENIED:
            found.append((line(at), "denied word", ""))
    for what, pattern in SHAPES.items():
        for match in pattern.finditer(text):
            found.append((line(match.start()), what, match[0]))
    for match in HOST.finditer(text):
        if match[0].lower() not in ALLOWED_HOSTS:
            found.append((line(match.start()), "host name", match[0]))
    return found


if __name__ == "__main__":
    for word in sys.argv[1:]:
        print(f"{word}: {'denied' if _fingerprint(word.lower()) in DENIED else 'allowed'}")
