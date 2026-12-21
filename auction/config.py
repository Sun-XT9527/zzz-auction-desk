"""Local runtime settings, validated before any window capture or network I/O."""
import json
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .catalog import ROOT, DB

RULES=json.loads((ROOT/"config/rules.json").read_text("utf8"))
if (RULES["catalog"]!=DB["version"] or RULES["board"]!={"columns":12,"rows":10}
        or RULES["players"]!=4 or RULES["early_auto_bid"] is not False):
    raise ValueError("规则版本与当前图鉴或识别模板不兼容")


class Settings(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True,str_strip_whitespace=True,allow_inf_nan=False)
    window:str=Field(min_length=1,max_length=255)
    fps:int=Field(ge=1,le=10)
    room:str
    entry_fee:int=Field(ge=0)
    risk:str=Field(min_length=1,max_length=60)
    model:str=Field(min_length=1,max_length=128)
    endpoint:str
    key_env:str=Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    timeout:float=Field(gt=0,le=120)
    reserve:float=Field(ge=0,le=60)
    max_requests:int=Field(ge=0,le=1000)
    min_request_seconds:float=Field(default=2.5,gt=0)
    max_connect_retries:int=Field(default=0,ge=0,le=2)
    frame_ttl:float=Field(default=1.5,gt=0,le=5)
    opacity:float=Field(ge=.4,le=1)
    x:int
    y:int

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls,url):
        p=urlsplit(url)
        if (p.scheme!="https" or not p.hostname or p.username is not None
                or p.password is not None or p.query or p.fragment):
            raise ValueError("仅支持不含凭据和查询参数的 HTTPS 接口")
        return url

    @model_validator(mode="after")
    def check_limits(self):
        if RULES["rooms"].get(self.room)!=self.entry_fee:
            raise ValueError("场次和入场费不匹配")
        if self.min_request_seconds>self.timeout:
            raise ValueError("最低请求时间超过超时设置")
        return self


def settings():
    return Settings.model_validate_json((ROOT/"config/settings.json").read_text("utf8")).model_dump()
