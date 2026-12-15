import java.io.*;
import java.util.*;

public class Main {
    public static void main(String[] args) throws IOException {
        StreamTokenizer in = new StreamTokenizer(new BufferedReader(new InputStreamReader(System.in)));
        in.nextToken(); int n = (int) in.nval;
        in.nextToken(); long target = (long) in.nval;
        Map<Long, Integer> seen = new HashMap<>();
        for (int i = 0; i < n; i++) {
            in.nextToken(); long value = (long) in.nval;
            Integer j = seen.get(target - value);
            if (j != null) { System.out.println(j + " " + i); return; }
            seen.put(value, i);
        }
    }
}
