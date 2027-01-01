tool_call tool=get_user_info outcome=format_error retries=1 field=employee_id received="abc"
tool_call tool=get_user_info outcome=format_error retries=1 field=employee_id received="abc"
tool_call tool=get_user_info outcome=format_error retries=2 field=employee_id received="abc"
tool_call tool=get_user_info outcome=format_error retries=2 field=employee_id received="abc" retry_exhausted=true
tool_call tool=get_user_department outcome=business_miss retries=0
tool_call tool=get_user_info outcome=system_error retries=0 exception_type=RuntimeError
==============================================================================
场景一：工号传成字符串 → 结构化错误 → 模型改用正确 ID → 查询成功
==============================================================================
[用户] 查一下 jack 的信息，员工 ID 我记成 abc 了。
[模型 → 工具 model] get_user_info {'user_name': 'jack', 'employee_id': 'abc'}
[工具返回 → 模型] {"status": "invalid_arguments", "error": "参数 employee_id 格式错误：期望正整数（如 12），你传入的是 \"abc\"。请修正后重试。", "errors": [{"field": "employee_id", "expected": "正整数（如 12）", "received": "abc", "message": "参数 employee_id 格式错误：期望正整数（如 1…
[模型 → 工具 model] get_user_info {'user_name': 'jack', 'employee_id': 1}
[工具返回 → 模型] {"birth_date": "1990-10-01", "employee_no": "1", "position": "HR", "email": "jack@cc.com", "entry_date": "2025-01-01", "create_time": "2025-06-17T07:32:54", "edit_time": "2025-06-17T07:32:54", "department_id": 1, "name"…
[模型回答] jack 在人力资源部，工号 1，状态为在职（status=2）。

==============================================================================
场景二：连续三次参数错误 → 达到重试上限 → 停止猜测、转问用户
==============================================================================
[用户] 查一下 jack 的信息，ID 是 abc。
[模型 → 工具 model] get_user_info {'user_name': 'jack', 'employee_id': 'abc'}
[工具返回 → 模型] {"status": "invalid_arguments", "error": "参数 employee_id 格式错误：期望正整数（如 12），你传入的是 \"abc\"。请修正后重试。", "errors": [{"field": "employee_id", "expected": "正整数（如 12）", "received": "abc", "message": "参数 employee_id 格式错误：期望正整数（如 1…
[模型 → 工具 model] get_user_info {'user_name': 'jack', 'employee_id': 'abc'}
[工具返回 → 模型] {"status": "invalid_arguments", "error": "参数 employee_id 格式错误：期望正整数（如 12），你传入的是 \"abc\"。请修正后重试。", "errors": [{"field": "employee_id", "expected": "正整数（如 12）", "received": "abc", "message": "参数 employee_id 格式错误：期望正整数（如 1…
[模型 → 工具 model] get_user_info {'user_name': 'jack', 'employee_id': 'abc'}
[工具返回 → 模型] {"status": "invalid_arguments", "error": "这个工具的调用已连续 2 次参数校验未通过。请让用户直接提供准确信息（如员工工号 A001、邮箱 name@company.com），不要继续猜测参数。", "errors": [{"field": "employee_id", "expected": "正整数（如 12）", "received": "abc", "message": "参数 emp…
[模型回答] 抱歉，员工 ID 我连续三次没能传对。请直接给我准确的员工 ID 或工号，我再查。

==============================================================================
场景三：业务无结果（查无此人）→ 不重试，如实回答
==============================================================================
[用户] 不存在的人在哪个部门？
[模型 → 工具 model] get_user_department {'user_name': '不存在的人'}
[工具返回 → 模型] {"status": "not_found", "error": "未找到符合所提供姓名及标识的员工，请核对信息。"}
[模型回答] 公司里没有查到叫“不存在的人”的员工，请确认姓名或提供工号。

==============================================================================
场景四：系统异常 → 不重试，返回友好错误且不泄露内部细节
==============================================================================
[用户] 帮我查一下 jack 的资料。
[模型 → 工具 model] get_user_info {'user_name': 'jack'}
[工具返回 → 模型] {"status": "system_error", "error": "员工信息查询暂时不可用，请稍后再试或联系管理员。"}
[模型回答] 员工信息查询暂时不可用，请稍后再试。

==============================================================================
调用指标（metrics.snapshot）
==============================================================================
get_user_department: {'total': 1, 'success': 0, 'format_error': 0, 'business_miss': 1, 'system_error': 0, 'retry': 0, 'retry_exhausted': 0, 'validation_errors': {}}
get_user_info: {'total': 6, 'success': 1, 'format_error': 4, 'business_miss': 0, 'system_error': 1, 'retry': 3, 'retry_exhausted': 1, 'validation_errors': {'employee_id': 4}}

---

真实服务日志（backend 运行中，POST /chat/invoke 触发工具调用）:

2027-01-01 09:53:12,851 INFO ai.tools.metrics tool_call tool=get_user_department outcome=success retries=0
