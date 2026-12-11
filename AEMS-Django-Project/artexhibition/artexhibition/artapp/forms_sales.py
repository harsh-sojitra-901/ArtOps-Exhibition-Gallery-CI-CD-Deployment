from decimal import Decimal

from django import forms


class MessageForm(forms.Form):
    body = forms.CharField(
        label='Message', max_length=2000,
        widget=forms.Textarea(attrs={'rows': 3, 'placeholder': 'Write your message...'}),
    )


class ReportSaleForm(forms.Form):
    price = forms.DecimalField(label='Price the buyer agreed to pay (Rs.)', min_value=Decimal('0.01'),
                               max_digits=10, decimal_places=2)


class BuyerResponseForm(forms.Form):
    ACTIONS = [('confirm', 'Yes, I bought it'), ('dispute', 'Something is wrong')]
    action = forms.ChoiceField(choices=ACTIONS)
    note = forms.CharField(required=False, max_length=1000, widget=forms.Textarea(attrs={'rows': 3}))

    def clean(self):
        data = super().clean()
        if data.get('action') == 'dispute' and not (data.get('note') or '').strip():
            self.add_error('note', 'Please tell us what is wrong.')
        return data


class ResolveSaleForm(forms.Form):
    ACTIONS = [('confirm', 'Confirm the sale'), ('cancel', 'Cancel the sale (artwork becomes available again)')]
    action = forms.ChoiceField(choices=ACTIONS, widget=forms.RadioSelect)
    final_price = forms.DecimalField(
        required=False, min_value=Decimal('0.01'), max_digits=10, decimal_places=2,
        label='Final price (Rs.)', help_text='Only fill this if the real price differs from the reported one.',
    )


class CommissionPaidForm(forms.Form):
    reference = forms.CharField(label='Transaction / reference no.', required=False, max_length=120)
    note = forms.CharField(required=False, max_length=250)
