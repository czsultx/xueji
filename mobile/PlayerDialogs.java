package cn.xueji.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.Color;
import android.text.InputFilter;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.ViewGroup;
import android.widget.ArrayAdapter;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.Spinner;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.Calendar;
import java.util.function.Consumer;

/** Modal dialog builders extracted from Player to keep video controller focused on playback. */
final class PlayerDialogs {
    interface NotesSaveListener {
        void onSave(String nextState, String nextNotes, JSONArray keepTags);
    }

    interface MilkSaveListener {
        void onSave(String note, String recordedAt);
    }

    private PlayerDialogs() {}

    static AlertDialog showNotesAndState(Activity activity, JSONObject info, String[] learningStates,
                                         int textMuted, NotesSaveListener onSave, Runnable onDismiss) {
        LinearLayout wrap = new LinearLayout(activity);
        wrap.setOrientation(LinearLayout.VERTICAL);
        wrap.setPadding(UiUtils.dp(activity, 20), UiUtils.dp(activity, 12), UiUtils.dp(activity, 20), UiUtils.dp(activity, 4));

        TextView stateLabel = new TextView(activity);
        stateLabel.setText("学习状态");
        stateLabel.setTextColor(textMuted);
        stateLabel.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        wrap.addView(stateLabel);

        Spinner stateSpinner = new Spinner(activity);
        ArrayAdapter<String> adapter = new ArrayAdapter<>(activity, android.R.layout.simple_spinner_item, learningStates);
        adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        stateSpinner.setAdapter(adapter);
        String curState = info.optString("state", "未学");
        for (int i = 0; i < learningStates.length; i++) {
            if (learningStates[i].equals(curState)) {
                stateSpinner.setSelection(i);
                break;
            }
        }
        LinearLayout.LayoutParams spLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        spLp.topMargin = UiUtils.dp(activity, 4);
        spLp.bottomMargin = UiUtils.dp(activity, 10);
        wrap.addView(stateSpinner, spLp);

        TextView notesLabel = new TextView(activity);
        notesLabel.setText("学习笔记");
        notesLabel.setTextColor(textMuted);
        notesLabel.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        wrap.addView(notesLabel);

        EditText notesInput = new EditText(activity);
        notesInput.setHint("记录要点或心得…");
        notesInput.setText(info.optString("notes", ""));
        notesInput.setTextColor(Color.WHITE);
        notesInput.setHintTextColor(0x88FFFFFF);
        notesInput.setMinLines(3);
        notesInput.setMaxLines(6);
        notesInput.setGravity(Gravity.TOP | Gravity.START);
        wrap.addView(notesInput);

        final JSONArray keepTags = info.optJSONArray("tags") != null ? info.optJSONArray("tags") : new JSONArray();
        AlertDialog dialog = new AlertDialog.Builder(activity, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                .setTitle("编辑笔记与学习状态")
                .setView(wrap)
                .setNegativeButton("取消", null)
                .setPositiveButton("保存", (d, i) -> {
                    String nextState = learningStates[Math.max(0, Math.min(learningStates.length - 1, stateSpinner.getSelectedItemPosition()))];
                    String nextNotes = notesInput.getText().toString();
                    onSave.onSave(nextState, nextNotes, keepTags);
                })
                .create();
        if (onDismiss != null) {
            dialog.setOnDismissListener(d -> onDismiss.run());
        }
        dialog.show();
        return dialog;
    }

    static AlertDialog showMilkDialog(Activity activity, JSONObject info, long posMs, SimpleDateFormat milkDateFmt,
                                      int surfaceGlass, int surfaceBorder, int textMuted,
                                      MilkSaveListener onSave, Runnable onDismiss) {
        JSONObject milk = info.optJSONObject("milk");
        long yearCount = milk == null ? 0 : milk.optLong("year");
        long totalCount = milk == null ? 0 : milk.optLong("total");

        LinearLayout wrap = new LinearLayout(activity);
        wrap.setOrientation(LinearLayout.VERTICAL);
        wrap.setPadding(UiUtils.dp(activity, 20), UiUtils.dp(activity, 12), UiUtils.dp(activity, 20), UiUtils.dp(activity, 4));

        TextView meta = new TextView(activity);
        meta.setText("当前位置：" + UiUtils.formatTime(posMs) + "\n本视频统计：本年 " + yearCount + " 杯 · 累计 " + totalCount + " 杯");
        meta.setTextColor(textMuted);
        meta.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f);
        meta.setPadding(0, 0, 0, UiUtils.dp(activity, 8));
        wrap.addView(meta);

        EditText dateInput = new EditText(activity);
        dateInput.setHint("记录时间（留空为当前，格式 YYYY-MM-DD HH:MM）");
        dateInput.setSingleLine(true);
        dateInput.setTextColor(Color.WHITE);
        dateInput.setHintTextColor(0x88FFFFFF);
        dateInput.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f);

        LinearLayout chipRow = new LinearLayout(activity);
        chipRow.setOrientation(LinearLayout.HORIZONTAL);
        TextView nowChip = PlayerUi.createPillButton(activity, "现在", surfaceGlass, surfaceBorder, v -> dateInput.setText(""));
        TextView yestChip = PlayerUi.createPillButton(activity, "昨天此时", surfaceGlass, surfaceBorder, v -> {
            Calendar cal = Calendar.getInstance();
            cal.add(Calendar.DAY_OF_YEAR, -1);
            dateInput.setText(milkDateFmt.format(cal.getTime()));
        });
        TextView twoDaysChip = PlayerUi.createPillButton(activity, "前天此时", surfaceGlass, surfaceBorder, v -> {
            Calendar cal = Calendar.getInstance();
            cal.add(Calendar.DAY_OF_YEAR, -2);
            dateInput.setText(milkDateFmt.format(cal.getTime()));
        });
        LinearLayout.LayoutParams cLp2 = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        cLp2.leftMargin = UiUtils.dp(activity, 6);
        LinearLayout.LayoutParams cLp3 = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        cLp3.leftMargin = UiUtils.dp(activity, 6);
        chipRow.addView(nowChip);
        chipRow.addView(yestChip, cLp2);
        chipRow.addView(twoDaysChip, cLp3);
        LinearLayout.LayoutParams chipWrapLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        chipWrapLp.bottomMargin = UiUtils.dp(activity, 6);
        wrap.addView(chipRow, chipWrapLp);
        wrap.addView(dateInput);

        EditText input = new EditText(activity);
        input.setHint("备注（可选）");
        input.setTextColor(Color.WHITE);
        input.setHintTextColor(0x88FFFFFF);
        input.setFilters(new InputFilter[]{new InputFilter.LengthFilter(500)});
        wrap.addView(input);

        AlertDialog dialog = new AlertDialog.Builder(activity, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                .setTitle("🥛 记录一杯牛奶")
                .setView(wrap)
                .setNegativeButton("取消", null)
                .setPositiveButton("确认记录", (d, i) -> {
                    String note = input.getText().toString().trim();
                    String rec = dateInput.getText().toString().trim();
                    onSave.onSave(note, rec);
                })
                .create();
        if (onDismiss != null) {
            dialog.setOnDismissListener(d -> onDismiss.run());
        }
        dialog.show();
        return dialog;
    }

    static AlertDialog showEditValue(Activity activity, String title, String initial,
                                     Consumer<String> commit, Runnable onDismiss) {
        EditText input = new EditText(activity);
        input.setText(initial);
        input.setTextColor(Color.WHITE);
        input.setHintTextColor(0x88FFFFFF);
        input.selectAll();
        FrameLayout wrap = new FrameLayout(activity);
        wrap.setPadding(UiUtils.dp(activity, 20), UiUtils.dp(activity, 12), UiUtils.dp(activity, 20), UiUtils.dp(activity, 4));
        wrap.addView(input);
        AlertDialog dialog = new AlertDialog.Builder(activity, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                .setTitle(title)
                .setView(wrap)
                .setNegativeButton("取消", null)
                .setPositiveButton("保存", (d, i) -> commit.accept(input.getText().toString().trim()))
                .create();
        if (onDismiss != null) {
            dialog.setOnDismissListener(d -> onDismiss.run());
        }
        dialog.show();
        return dialog;
    }
}
