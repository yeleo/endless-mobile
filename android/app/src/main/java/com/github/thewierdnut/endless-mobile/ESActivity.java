package com.github.thewierdnut.endless_mobile;


import org.libsdl.app.SDLActivity;
import android.content.Intent;
import java.io.OutputStream;
import java.io.InputStream;
import java.io.BufferedInputStream;
import android.net.Uri;
import java.io.IOException;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.os.Build;
import android.text.InputFilter;
import android.text.InputType;
import android.text.Spanned;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.Window;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.TextView;
import android.widget.Toast;
import java.nio.charset.StandardCharsets;
import java.io.ByteArrayOutputStream;
import java.io.FileOutputStream;
import java.io.File;
import java.util.zip.ZipInputStream;
import java.util.zip.ZipEntry;
import android.provider.OpenableColumns;
import android.database.Cursor;

import android.util.Log;

/**
    SDL Activity.
*/
public class ESActivity extends SDLActivity
{
    static int SAVE_FILE = 1;
    static int GET_FILE = 2;
    static int UNZIP_PLUGIN = 3;

    protected String[] getLibraries()
    {
        return new String[] {
            // Everything is statically linked
            // "SDL2",
            // "SDL2_image",
            // "SDL2_mixer",
            // "SDL2_net",
            // "SDL2_ttf",
            "main"
        };
    }

    // Delete a folder recursively
    void deleteFolder(File path)
    {
        if (path.isDirectory())
        {
            for (File child: path.listFiles())
            {
                deleteFolder(child);
            }
        }
        path.delete();
    }

    // Call to save a file using an intent
    protected void saveFile(String filename, byte[] content)
    {
        save_file_content = content;
        Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("text/plain");
        intent.putExtra(Intent.EXTRA_TITLE, filename);
        startActivityForResult(intent, SAVE_FILE);
    }

    private String getDisplayName(Uri uri)
    {
        if (uri == null)
            return "";
        String name = null;
        if ("content".equals(uri.getScheme()))
        {
            Cursor cursor = null;
            try
            {
                cursor = getContext().getContentResolver().query(uri, null, null, null, null);
                if (cursor != null && cursor.moveToFirst())
                {
                    int idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                    if (idx >= 0)
                        name = cursor.getString(idx);
                }
            }
            catch (Exception ignored)
            {
            }
            finally
            {
                if (cursor != null)
                    cursor.close();
            }
        }
        if (name == null || name.isEmpty())
        {
            name = uri.getPath();
            if (name != null)
            {
                int cut = name.lastIndexOf('/');
                if (cut != -1)
                    name = name.substring(cut + 1);
            }
        }
        return name != null ? name : "";
    }

    // Call to request a file using an intent
    protected byte[] getFile(String prompt, String mime_type)
    {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        if (mime_type == null || mime_type.isEmpty() || "text/plain".equals(mime_type))
        {
            intent.setType("*/*");
            intent.putExtra(Intent.EXTRA_MIME_TYPES, new String[]{"text/plain", "application/octet-stream"});
        }
        else
        {
            intent.setType(mime_type);
        }
        loaded_file_content = null;
        synchronized(load_file_lock)
        {
            load_file_lock[0] = 0;
            try
            {
                startActivityForResult(intent, GET_FILE);
                while (0 == load_file_lock[0])
                {
                    load_file_lock.wait();
                }
            }
            catch(Exception e)
            {
                Log.e("SDL-Debug", "Failed to open file picker", e);
                return null;
            }
        }
        byte[] ret = loaded_file_content;
        loaded_file_content = null;
        return ret;
    }

    // Call to unzip a plugin
    protected boolean promptUserAndUnzipPlugin(String prompt, String path)
    {
        Intent intent = new Intent(Intent.ACTION_GET_CONTENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("application/zip");
        synchronized(zip_file_lock)
        {
            unzip_path = path + "/";
            zip_file_lock[0] = 0;
            startActivityForResult(Intent.createChooser(intent, prompt), UNZIP_PLUGIN);
            //startActivityForResult(intent, UNZIP_PLUGIN);
            // wait until intent finishes
            try
            {
                while (0 == zip_file_lock[0])
                {
                    zip_file_lock.wait();
                }
            }
            catch(InterruptedException e)
            {
                return false;
            }
        }
        return zip_file_lock[0] == 1;
    }

    @Override
    public void onActivityResult(int requestCode, int resultCode, Intent data)
    {
        if(requestCode == SAVE_FILE && resultCode == Activity.RESULT_OK)
        {
            Uri uri = data.getData();
            try
            {
                OutputStream output = getContext().getContentResolver().openOutputStream(uri);

                output.write(save_file_content);
                output.flush();
                output.close();
                save_file_content = null;
            }
            catch(IOException e)
            {
                Toast.makeText(this, "无法保存文件至 " + uri.getEncodedPath(), Toast.LENGTH_SHORT).show();
            }
        }
        else if(requestCode == GET_FILE)
        {
            try
            {
                if (resultCode == Activity.RESULT_OK && data != null && data.getData() != null)
                {
                    Uri uri = data.getData();
                    String displayName = getDisplayName(uri);
                    try (InputStream input = getContext().getContentResolver().openInputStream(uri))
                    {
                        if (input == null)
                            throw new IOException("无法打开文件流");
                        ByteArrayOutputStream bs = new ByteArrayOutputStream();
                        byte[] buffer = new byte[4096];
                        int n = 0;
                        while ((n = input.read(buffer)) != -1)
                        {
                            bs.write(buffer, 0, n);
                        }
                        loaded_file_content = bs.toByteArray();
                    }
                    catch(Exception e)
                    {
                        loaded_file_content = null;
                        Log.e("SDL-Debug", "Failed to read selected file: " + displayName, e);
                        Toast.makeText(this, "无法读取文件：" + (displayName.isEmpty() ? uri.getEncodedPath() : displayName), Toast.LENGTH_SHORT).show();
                    }
                }
            }
            finally
            {
                // Always unblock the getFile function to prevent deadlocking the SDL thread.
                synchronized(load_file_lock)
                {
                    load_file_lock[0] = 1;
                    load_file_lock.notifyAll();
                }
            }
        }
        else if(requestCode == UNZIP_PLUGIN)
        {
            int status = 0;
            if (resultCode == Activity.RESULT_OK)
            {
                Uri uri = data.getData();
                try
                {
                    // Retrieve the filename from the data uri
                    String zipfilename = null;
                    if (uri.getScheme().equals("content"))
                    {
                        Cursor cursor = getContext().getContentResolver().query(uri, null, null, null, null);
                        try
                        {
                            if (cursor != null && cursor.moveToFirst())
                            {
                                zipfilename = cursor.getString(cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME));
                            }
                        }
                        finally
                        {
                            cursor.close();
                        }
                    }
                    if (zipfilename == null)
                    {
                        zipfilename = uri.getPath();
                        int cut = zipfilename.lastIndexOf('/');
                        if (cut != -1)
                        {
                            zipfilename = zipfilename.substring(cut + 1);
                        }
                    }
                    if (zipfilename != null && zipfilename.endsWith(".zip"))
                    {
                        zipfilename = zipfilename.substring(0, zipfilename.length() - 4);
                    }
                    
                    String unzipped_path = unzip_path;
                    if (zipfilename != null)
                    {
                        unzipped_path = unzipped_path + "tmp_" + zipfilename + "/";
                    }

                    File base_path = new File(unzipped_path);
                    base_path.mkdirs();

                    InputStream is = getContext().getContentResolver().openInputStream(uri);
                    ZipInputStream zip = new ZipInputStream(new BufferedInputStream(is));
                    ZipEntry e;
                    Boolean is_nested = true;
                    while ((e = zip.getNextEntry()) != null)
                    {
                        String path = unzipped_path + e.getName();
                        Log.e("SDL-Debug", "Unzipping " + path);

                        if (e.getName().startsWith("data/") ||
                            e.getName().startsWith("images/") ||
                            e.getName().startsWith("sounds/"))
                        {
                            is_nested = false;
                        }
                        if (e.isDirectory())
                        {
                            File f = new File(path);
                            f.mkdirs();
                        }
                        else
                        {
                            File f = new File(path);
                            f = f.getParentFile();
                            f.mkdirs();
                            FileOutputStream os = new FileOutputStream(path);
                            byte[] buffer = new byte[8192];
                            int len;
                            while ((len = zip.read(buffer)) != -1)
                            {
                                os.write(buffer, 0, len);
                            }
                            os.close();
                        }
                        zip.closeEntry();
                    }

                    zip.close();

                    // post-unzip cleanup
                    if (zipfilename != null)
                    {
                        if (is_nested && zipfilename != null)
                        {
                            // We have detected the plugin folders nested within
                            // a subfolder. Move everything up one level.
                            File oldDir = new File(unzipped_path);
                            for (String child: oldDir.list())
                            {
                                File nested = new File(unzipped_path + "/" + child);
                                nested.renameTo(new File(unzip_path + "/" + child));
                            }
                            oldDir.delete();
                        }
                        else
                        {
                            // The unzipped path has the correct structure.
                            // Delete the old plugin if it exists, and move the
                            // temp folder there instead.
                            File newDir = new File(unzip_path + zipfilename);
                            if (newDir.exists())
                                deleteFolder(newDir);
                            File oldDir = new File(unzipped_path);
                            oldDir.renameTo(newDir);
                        }
                    }
                    Log.e("SDL-Debug", "Unzip finished");

                    status = 1; // success
                }
                catch(IOException e)
                {
                    Log.e("SDL-Debug", "IOException", e);
                    status = 2; // failure
                    Toast.makeText(this, "无法读取或解压文件 " + uri.getEncodedPath(), Toast.LENGTH_SHORT).show();
                }
            }
            else
            {
                status = 2; // failure
            }
            // unblock the getFile function
            synchronized(zip_file_lock)
            {
                zip_file_lock[0] = status;
                zip_file_lock.notify();
            }
        }
    }

    private native void nativeSubmitTextInput(String utf8Text);

    public void openNativeTextInput(final String title, final String initialText, final int maxBytes)
    {
        runOnUiThread(new Runnable()
        {
            @Override
            public void run()
            {
                if (isFinishing())
                    return;
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.JELLY_BEAN_MR1 && isDestroyed())
                    return;
                if (activeTextDialog != null && activeTextDialog.isShowing())
                    activeTextDialog.dismiss();

                final EditText editText = new EditText(ESActivity.this);
                editText.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
                editText.setSingleLine(true);
                editText.setImeOptions(EditorInfo.IME_ACTION_DONE | EditorInfo.IME_FLAG_NO_EXTRACT_UI);

                InputFilter surrogateFilter = new InputFilter()
                {
                    @Override
                    public CharSequence filter(CharSequence source, int start, int end,
                        Spanned dest, int dstart, int dend)
                    {
                        boolean hasSurrogate = false;
                        for (int i = start; i < end; ++i)
                        {
                            if (Character.isSurrogate(source.charAt(i)))
                            {
                                hasSurrogate = true;
                                break;
                            }
                        }
                        if (!hasSurrogate)
                            return null;
                        StringBuilder sb = new StringBuilder(end - start);
                        for (int i = start; i < end; ++i)
                        {
                            char c = source.charAt(i);
                            if (!Character.isSurrogate(c))
                                sb.append(c);
                        }
                        return sb.toString();
                    }
                };

                if (maxBytes > 0)
                {
                    InputFilter maxBytesFilter = new InputFilter()
                    {
                        @Override
                        public CharSequence filter(CharSequence source, int start, int end,
                            Spanned dest, int dstart, int dend)
                        {
                            int keepBytes = maxBytes - (dest.toString().getBytes(StandardCharsets.UTF_8).length
                                - dest.subSequence(dstart, dend).toString().getBytes(StandardCharsets.UTF_8).length);
                            if (keepBytes <= 0)
                                return "";
                            String srcStr = source.subSequence(start, end).toString();
                            if (srcStr.getBytes(StandardCharsets.UTF_8).length <= keepBytes)
                                return null;
                            int outEnd = 0;
                            int usedBytes = 0;
                            while (outEnd < srcStr.length())
                            {
                                int cp = srcStr.codePointAt(outEnd);
                                int charCount = Character.charCount(cp);
                                int cpBytes = srcStr.substring(outEnd, outEnd + charCount)
                                    .getBytes(StandardCharsets.UTF_8).length;
                                if (usedBytes + cpBytes > keepBytes)
                                    break;
                                usedBytes += cpBytes;
                                outEnd += charCount;
                            }
                            return srcStr.substring(0, outEnd);
                        }
                    };
                    editText.setFilters(new InputFilter[] { surrogateFilter, maxBytesFilter });
                }
                else
                {
                    editText.setFilters(new InputFilter[] { surrogateFilter });
                }

                if (initialText != null)
                {
                    editText.setText(initialText);
                    editText.setSelection(editText.getText().length());
                }

                FrameLayout container = new FrameLayout(ESActivity.this);
                int padH = (int)(16 * getResources().getDisplayMetrics().density);
                int padV = (int)(8 * getResources().getDisplayMetrics().density);
                container.setPadding(padH, padV, padH, 0);
                container.addView(editText);

                AlertDialog.Builder builder = new AlertDialog.Builder(ESActivity.this);
                builder.setTitle(title != null ? title : "");
                builder.setView(container);
                builder.setPositiveButton("确定", new DialogInterface.OnClickListener()
                {
                    @Override
                    public void onClick(DialogInterface dialog, int which)
                    {
                        nativeSubmitTextInput(editText.getText().toString());
                    }
                });
                builder.setNegativeButton("取消", null);

                final AlertDialog dialog = builder.create();
                activeTextDialog = dialog;

                editText.setOnEditorActionListener(new TextView.OnEditorActionListener()
                {
                    @Override
                    public boolean onEditorAction(TextView v, int actionId, KeyEvent event)
                    {
                        if (actionId == EditorInfo.IME_ACTION_DONE ||
                            (event != null && event.getKeyCode() == KeyEvent.KEYCODE_ENTER
                                && event.getAction() == KeyEvent.ACTION_DOWN))
                        {
                            nativeSubmitTextInput(editText.getText().toString());
                            dialog.dismiss();
                            return true;
                        }
                        return false;
                    }
                });

                Window window = dialog.getWindow();
                if (window != null)
                {
                    WindowManager.LayoutParams lp = window.getAttributes();
                    lp.gravity = Gravity.TOP | Gravity.CENTER_HORIZONTAL;
                    lp.y = (int)(8 * getResources().getDisplayMetrics().density);
                    window.setAttributes(lp);
                    window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_VISIBLE);
                }

                dialog.show();
                editText.requestFocus();
            }
        });
    }

    AlertDialog activeTextDialog;
    byte[] save_file_content;
    byte[] loaded_file_content;
    int[] load_file_lock = new int[1];
    int[] zip_file_lock = new int[1]; // 0 pending, 1 success, 2 failure
    String unzip_path;
}


