# -*- coding: UTF-8 -*-

import requests
import time
import os
from requests.exceptions import RequestException
from collections import defaultdict

TOKEN_LIST = os.getenv('TOKEN_LIST', '')
SEND_KEY_LIST = os.getenv('SEND_KEY_LIST', '')

# 接口配置
url = 'https://m.jlc.com/api/activity/sign/signIn?source=3'
gold_bean_url = "https://m.jlc.com/api/appPlatform/center/assets/selectPersonalAssetsInfo"
seventh_day_url = "https://m.jlc.com/api/activity/sign/receiveVoucher"


class SignError(Exception):
    """只包含可公开的错误描述，不包含原始响应、请求头或密钥。"""


def send_msg_by_server(send_key, title, content):
    try:
        response = requests.post(f'https://sctapi.ftqq.com/{send_key}.send',
                                 data={'title': title, 'desp': content},
                                 timeout=15, allow_redirects=False)
        payload = response.json()
        return (response.status_code == 200 and isinstance(payload, dict)
                and payload.get('code') == 0)
    except (RequestException, ValueError):
        # 异常中的完整 URL 可能含有 SendKey。
        return False


def request_json(endpoint, headers, stage, attempts=1):
    # 仅查询余额可重试。签到、领奖可能已生效，响应丢失不能自动重放。
    for attempt in range(1, attempts + 1):
        try:
            response = requests.get(endpoint, headers=headers, timeout=15,
                                    allow_redirects=False)
        except (requests.Timeout, requests.ConnectionError):
            reason = '网络连接失败或超时'
        except RequestException:
            raise SignError(f'{stage}：请求异常') from None
        else:
            code = response.status_code
            if code in (401, 403):
                raise SignError(f'{stage}：HTTP {code}，授权被拒绝，请检查账号授权。')
            if 200 <= code < 300:
                try:
                    result = response.json()
                except ValueError:
                    raise SignError(f'{stage}：响应不是有效 JSON') from None
                if not isinstance(result, dict):
                    raise SignError(f'{stage}：返回格式异常')
                if str(result.get('code')) in ('401', '403'):
                    raise SignError(f'{stage}：服务端拒绝授权，请检查账号授权。')
                return result
            reason = f'HTTP {code}'
            if not 500 <= code < 600:
                raise SignError(f'{stage}：{reason}')
        if attempt == attempts:
            raise SignError(f'{stage}：{reason}')
        time.sleep(5 * attempt)


def balance(headers, stage, attempts=1):
    result = request_json(gold_bean_url, headers, stage, attempts)
    data = result.get('data')
    if result.get('success') is False or not isinstance(data, dict):
        raise SignError(f'{stage}：无法取得账户资产，请检查登录状态或接口返回。')
    value = data.get('integralVoucher')
    if type(value) is int or (isinstance(value, str) and value.isdecimal()):
        return int(value)
    raise SignError(f'{stage}：无法确认金豆余额')


def sign_in(access_token):
    headers = {
        'X-JLC-AccessToken': access_token,
        'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_2_1 like Mac OS X) '
                      'AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 Html5Plus/1.0 (Immersed/20) JlcMobileApp',
    }

    before = balance(headers, '签到前查询余额', attempts=3)
    result = request_json(url, headers, '签到')
    if not result.get('success'):
        message = str(result.get('message') or '')
        if any(word in message for word in ('已经签到', '今日已签到', '今天已签到')):
            return None
        raise SignError('签到未成功，请在嘉立创核对签到状态。')
    data = result.get('data')
    if not isinstance(data, dict) or type(data.get('status')) is not int or data['status'] <= 0:
        raise SignError('签到结果不明确，请核对金豆明细。')
    gain = data.get('gainNum')
    if type(gain) is not int or gain < 0:
        raise SignError('签到返回的奖励数量不明确，请核对金豆明细。')
    if gain == 0:
        voucher = request_json(seventh_day_url, headers, '领取奖励')
        if not voucher.get('success'):
            raise SignError('已提交签到，但领取奖励未成功。')
    after = balance(headers, '签到后查询余额')
    if after <= before:
        time.sleep(5)
        after = balance(headers, '复核余额')
    if after <= before:
        raise SignError('签到接口返回成功，但尚未确认余额增加，可能延迟到账，请查看金豆明细。')
    return f'金豆余额：{before} → {after}（净增 {after - before}）。'


def main():
    tokens = [item.strip() for item in TOKEN_LIST.split(',')]
    keys = [item.strip() for item in SEND_KEY_LIST.split(',')]
    if not all(tokens) or not all(keys) or len(tokens) != len(keys):
        print('::error::TOKEN_LIST 与 SEND_KEY_LIST 均需填写，且数量必须一致。')
        return 1
    messages = defaultdict(list)
    failed_groups = set()
    for index, (token, key) in enumerate(zip(tokens, keys), 1):
        label = f'账号 {index}'
        try:
            report = sign_in(token)
        except SignError as exc:
            report = str(exc)
            failed_groups.add(key)
            print(f'::error::{label}：{report}')
        except Exception:
            report = '脚本内部异常，未能确认签到结果。'
            failed_groups.add(key)
            print(f'::error::{label}：{report}')
        else:
            print(f'{label}：' + ('余额已增加' if report else '今日已签到，本次未验证到账'))
        if report:
            messages[key].append(f'{label}：{report}')
    failed = bool(failed_groups)
    for key, lines in messages.items():
        title = '嘉立创签到异常' if key in failed_groups else '嘉立创签到汇总'
        if not send_msg_by_server(key, title, '\n\n'.join(lines)):
            print('::error::通知未确认发送成功，请检查通知配置。')
            failed = True
        else:
            print('通知服务已接受推送。')
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
