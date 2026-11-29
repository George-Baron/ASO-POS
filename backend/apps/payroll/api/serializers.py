from rest_framework import serializers

from apps.payroll.models import Employee, PayComponent, PayrollRuleSet, PayRun, Payslip, PayslipLine, TaxBand


class EmployeeSerializer(serializers.ModelSerializer):
    component_amounts = serializers.SerializerMethodField()

    class Meta:
        model = Employee
        fields = ["id", "company", "branch", "code", "full_name", "department", "job_title", "phone", "start_date", "end_date", "monthly_basic", "bank_name",
                  "bank_account", "is_active", "component_amounts"]
        read_only_fields = fields

    def get_component_amounts(self, obj) -> dict:
        return {x.code: str(x.amount) for x in obj.component_amounts.all()}


class EmployeeCreateSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    branch = serializers.IntegerField()
    code = serializers.CharField(max_length=30)
    full_name = serializers.CharField(max_length=200)
    start_date = serializers.DateField()
    monthly_basic = serializers.CharField(max_length=24)
    department = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    job_title = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    phone = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    bank_name = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    bank_account = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    component_amounts = serializers.DictField(child=serializers.CharField(), required=False, default=dict)


class EmployeeUpdateSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=200, required=False)
    monthly_basic = serializers.CharField(max_length=24, required=False)
    department = serializers.CharField(max_length=100, required=False, allow_blank=True)
    job_title = serializers.CharField(max_length=100, required=False, allow_blank=True)
    phone = serializers.CharField(max_length=40, required=False, allow_blank=True)
    bank_name = serializers.CharField(max_length=100, required=False, allow_blank=True)
    bank_account = serializers.CharField(max_length=40, required=False, allow_blank=True)
    start_date = serializers.DateField(required=False)
    end_date = serializers.DateField(required=False, allow_null=True)
    is_active = serializers.BooleanField(required=False)
    component_amounts = serializers.DictField(child=serializers.CharField(), required=False)


class ComponentSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayComponent
        fields = ["id", "code", "name", "kind", "calc", "rate", "amount", "taxable", "pensionable", "reduces_taxable", "expense_account", "liability_account"]
        read_only_fields = fields


class BandSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaxBand
        fields = ["id", "lower", "upper", "rate"]
        read_only_fields = fields


class RuleSetSerializer(serializers.ModelSerializer):
    components = ComponentSerializer(many=True, read_only=True)
    bands = BandSerializer(many=True, read_only=True)
    reviewed_by_name = serializers.SerializerMethodField()

    class Meta:
        model = PayrollRuleSet
        fields = ["id", "company", "name", "valid_from", "valid_to", "status", "basic_account", "basic_taxable", "basic_pensionable", "annual_fixed_relief",
                  "annual_relief_percent", "source_note", "reviewed_by_name", "reviewed_at", "components", "bands"]
        read_only_fields = fields

    def get_reviewed_by_name(self, obj) -> str:
        return (obj.reviewed_by.full_name or obj.reviewed_by.email) if obj.reviewed_by_id else ""


class PayComponentInSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=20)
    name = serializers.CharField(max_length=120)
    kind = serializers.CharField(max_length=10)
    calc = serializers.CharField(max_length=24)
    rate = serializers.CharField(max_length=12, required=False, default="0")
    amount = serializers.CharField(max_length=24, required=False, default="0")
    taxable = serializers.BooleanField(required=False, default=False)
    pensionable = serializers.BooleanField(required=False, default=False)
    reduces_taxable = serializers.BooleanField(required=False, default=False)
    expense_account = serializers.IntegerField(required=False, allow_null=True, default=None)
    liability_account = serializers.IntegerField(required=False, allow_null=True, default=None)


class PayBandInSerializer(serializers.Serializer):
    lower = serializers.CharField(max_length=24)
    upper = serializers.CharField(max_length=24, required=False, allow_null=True, allow_blank=True, default=None)
    rate = serializers.CharField(max_length=12)


class RuleSetWriteSerializer(serializers.Serializer):
    company = serializers.IntegerField(required=False)
    name = serializers.CharField(max_length=120)
    valid_from = serializers.DateField()
    valid_to = serializers.DateField(required=False, allow_null=True, default=None)
    basic_account = serializers.IntegerField()
    basic_taxable = serializers.BooleanField(required=False, default=True)
    basic_pensionable = serializers.BooleanField(required=False, default=True)
    annual_fixed_relief = serializers.CharField(max_length=24, required=False, default="0")
    annual_relief_percent = serializers.CharField(max_length=12, required=False, default="0")
    source_note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    components = PayComponentInSerializer(many=True, required=False, default=list)
    bands = PayBandInSerializer(many=True, required=False, default=list)


class RuleSetCopySerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    valid_from = serializers.DateField()


class PayslipLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayslipLine
        fields = ["kind", "code", "name", "amount"]
        read_only_fields = fields


class PayslipSerializer(serializers.ModelSerializer):
    employee_code = serializers.CharField(source="employee.code", read_only=True)
    employee_name = serializers.CharField(source="employee.full_name", read_only=True)
    lines = PayslipLineSerializer(many=True, read_only=True)

    class Meta:
        model = Payslip
        fields = ["id", "employee", "employee_code", "employee_name", "basic", "gross", "deductions", "tax", "net", "employer_cost", "lines"]
        read_only_fields = fields


class PayRunSerializer(serializers.ModelSerializer):
    rule_set_name = serializers.CharField(source="rule_set.name", read_only=True)
    rule_set_status = serializers.CharField(source="rule_set.status", read_only=True)
    payslips = PayslipSerializer(many=True, read_only=True)

    class Meta:
        model = PayRun
        fields = ["id", "company", "branch", "reference", "period_start", "period_end", "rule_set", "rule_set_name", "rule_set_status", "status", "total_gross",
                  "total_deductions", "total_tax", "total_net", "total_employer", "created_by", "approved_by", "posted_on", "reason", "payslips"]
        read_only_fields = fields


class PayRunCreateSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    branch = serializers.IntegerField()
    rule_set = serializers.IntegerField()
    period_start = serializers.DateField()
    period_end = serializers.DateField()
    client_key = serializers.CharField(max_length=64)


class PayrollReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class PayRunPaySerializer(serializers.Serializer):
    from_account = serializers.IntegerField()


class PayrollAccountsSerializer(serializers.Serializer):
    company = serializers.IntegerField()
    net_pay_payable = serializers.IntegerField()
    tax_payable = serializers.IntegerField()
